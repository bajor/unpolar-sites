"""Deterministic pnpm workspace architecture diagram generator and DIAG-01 checker."""

from __future__ import annotations

import json
import re
import xml.etree.ElementTree as ET
from dataclasses import dataclass
from pathlib import Path
from xml.sax.saxutils import escape as xml_escape

from .git_utils import match_glob

DEFAULT_DIAGRAM_REL_PATH = "docs/diagrams/architecture.svg"

GROUP_ORDER: tuple[str, ...] = ("contract", "packages", "plugins", "other", "external")
PURE_GROUPS: frozenset[str] = frozenset({"contract", "plugins"})

GROUP_META: dict[str, tuple[str, str, str, str, str]] = {
    # key -> (title, group_fill, group_stroke, node_fill, node_stroke)
    "contract": ("SitePlugin Contract (PURE-01)", "#ecfdf5", "#047857", "#ffffff", "#059669"),
    "packages": ("Workspace Packages", "#eff6ff", "#1d4ed8", "#ffffff", "#2563eb"),
    "plugins": ("Bundled Site Plugins (PURE-01)", "#f5f3ff", "#6d28d9", "#ffffff", "#7c3aed"),
    "other": ("Additional Workspace Packages", "#f8fafc", "#475569", "#ffffff", "#64748b"),
    "external": ("External Dependencies", "#fffbeb", "#b45309", "#ffffff", "#d97706"),
}

RUNTIME_DEP_SECTIONS: tuple[str, ...] = (
    "dependencies",
    "peerDependencies",
    "optionalDependencies",
)
ALL_DEP_SECTIONS: tuple[str, ...] = (*RUNTIME_DEP_SECTIONS, "devDependencies")
SKIP_WALK_PARTS: frozenset[str] = frozenset({"node_modules", ".git", "dist", "build"})

NODE_WIDTH = 244
NODE_HEIGHT = 58
NODE_GAP_X = 56
GROUP_PAD_X = 28
GROUP_PAD_TOP = 38
GROUP_PAD_BOTTOM = 22
GROUP_GAP_Y = 64
CANVAS_PAD_X = 40
HEADER_HEIGHT = 68
FOOTER_HEIGHT = 54


@dataclass(frozen=True)
class WorkspacePackage:
    """One pnpm workspace package declared under pnpm-workspace.yaml."""

    name: str
    rel_path: str
    group: str
    dependencies: tuple[str, ...]


@dataclass(frozen=True)
class WorkspaceGraph:
    """Deterministic graph of pnpm workspace packages and declared dependency edges."""

    workspace_name: str
    packages: tuple[WorkspacePackage, ...]
    edges: tuple[tuple[str, str], ...]


@dataclass(frozen=True)
class _NodeBox:
    x: int
    y: int
    width: int
    height: int
    group: str


def _strip_yaml_comment(raw: str) -> str:
    """Strip an unquoted trailing YAML comment from a scalar line."""
    quote: str | None = None
    for idx, ch in enumerate(raw):
        if quote is not None:
            quote = None if ch == quote else quote
            continue
        if ch in ("'", '"'):
            quote = ch
        elif ch == "#" and (idx == 0 or raw[idx - 1].isspace()):
            return raw[:idx].rstrip()
    return raw.rstrip()


def _parse_workspace_patterns(yaml_text: str) -> tuple[list[str], list[str]]:
    """Parse include and exclude glob patterns from pnpm-workspace.yaml packages list."""
    includes: list[str] = []
    excludes: list[str] = []
    in_packages = False
    for line in yaml_text.splitlines():
        cleaned = _strip_yaml_comment(line)
        stripped = cleaned.strip()
        if not stripped:
            continue
        if not line[0].isspace() and not stripped.startswith("-"):
            in_packages = stripped == "packages:"
            continue
        if not in_packages or not stripped.startswith("-"):
            continue
        item = stripped[1:].strip()
        if len(item) >= 2 and item[0] == item[-1] and item[0] in ("'", '"'):
            item = item[1:-1]
        pattern = item.strip().strip("/")
        if not pattern:
            continue
        (excludes if pattern.startswith("!") else includes).append(
            pattern[1:].strip().strip("/") if pattern.startswith("!") else pattern
        )
    if not includes:
        raise ValueError("DIAG-01: pnpm-workspace.yaml declares no 'packages:' patterns")
    return includes, excludes


def _classify_package_group(rel_path: str) -> str:
    if rel_path == "packages/contract":
        return "contract"
    if rel_path.startswith("packages/"):
        return "packages"
    if rel_path.startswith("plugins/"):
        return "plugins"
    return "other"


def _resolve_workspace_pkg_dir(
    candidate: Path, resolved_root: Path, excludes: list[str]
) -> tuple[str, Path] | None:
    if not candidate.is_dir() or candidate.is_symlink():
        return None
    resolved = candidate.resolve()
    if not resolved.is_relative_to(resolved_root):
        return None
    rel_path = resolved.relative_to(resolved_root)
    rel = rel_path.as_posix()
    if any(part in SKIP_WALK_PARTS for part in rel_path.parts):
        return None
    if any(match_glob(rel, excl) for excl in excludes):
        return None
    pkg_json = resolved / "package.json"
    if not pkg_json.is_file() or pkg_json.is_symlink():
        return None
    return rel, resolved


def _expand_workspace_dirs(root: Path, includes: list[str], excludes: list[str]) -> list[Path]:
    """Expand pnpm-workspace.yaml patterns into sorted workspace package directories."""
    resolved_root = root.resolve()
    candidates = [path for pattern in includes for path in sorted(resolved_root.glob(pattern))]
    matched: dict[str, Path] = {}
    for candidate in candidates:
        entry = _resolve_workspace_pkg_dir(candidate, resolved_root, excludes)
        if entry is not None:
            matched[entry[0]] = entry[1]
    return [matched[key] for key in sorted(matched)]


def _read_json_object(path: Path, label: str) -> dict[str, object]:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise ValueError(f"DIAG-01: failed to read {label}: {exc}") from exc
    if not isinstance(data, dict):
        raise TypeError(f"DIAG-01: {label} root must be a JSON object")
    return data


def _collect_section_deps(
    raw_section: object,
    section: str,
    workspace_names: set[str],
) -> set[str]:
    if not isinstance(raw_section, dict):
        return set()
    found: set[str] = set()
    for dep_name, dep_spec in raw_section.items():
        if not isinstance(dep_name, str) or not dep_name.strip():
            continue
        is_workspace = dep_name in workspace_names or (
            isinstance(dep_spec, str) and dep_spec.startswith("workspace:")
        )
        if is_workspace or section in RUNTIME_DEP_SECTIONS:
            found.add(dep_name)
    return found


def _extract_declared_deps(
    pkg_data: dict[str, object],
    workspace_names: set[str],
) -> tuple[str, ...]:
    """Collect sorted workspace edges (all dep sections) plus external runtime deps."""
    deps: set[str] = set()
    for section in ALL_DEP_SECTIONS:
        deps.update(_collect_section_deps(pkg_data.get(section), section, workspace_names))
    return tuple(sorted(deps))


def _load_raw_packages(
    resolved_root: Path, pkg_dirs: list[Path]
) -> tuple[list[tuple[str, str, dict[str, object]]], set[str]]:
    raw_entries: list[tuple[str, str, dict[str, object]]] = []
    seen_names: set[str] = set()
    for pkg_dir in pkg_dirs:
        rel_path = pkg_dir.relative_to(resolved_root).as_posix()
        pkg_data = _read_json_object(pkg_dir / "package.json", f"{rel_path}/package.json")
        raw_name = pkg_data.get("name")
        name = raw_name.strip() if isinstance(raw_name, str) else ""
        if not name:
            raise ValueError(f"DIAG-01: {rel_path}/package.json is missing a non-empty 'name'")
        if name in seen_names:
            raise ValueError(f"DIAG-01: duplicate workspace package name '{name}'")
        seen_names.add(name)
        raw_entries.append((name, rel_path, pkg_data))
    return raw_entries, seen_names


def _read_workspace_name(root: Path) -> str:
    root_pkg_path = root / "package.json"
    if not root_pkg_path.is_file() or root_pkg_path.is_symlink():
        raise ValueError("DIAG-01: package.json is missing at repository root")
    root_pkg = _read_json_object(root_pkg_path, "package.json")
    raw_name = root_pkg.get("name")
    return raw_name.strip() if isinstance(raw_name, str) and raw_name.strip() else root.name


def parse_workspace_manifests(root: Path) -> WorkspaceGraph:
    """Parse root package.json, pnpm-workspace.yaml, and workspace manifests."""
    workspace_name = _read_workspace_name(root)
    ws_yaml_path = root / "pnpm-workspace.yaml"
    if not ws_yaml_path.is_file() or ws_yaml_path.is_symlink():
        raise ValueError("DIAG-01: pnpm-workspace.yaml is missing at repository root")
    includes, excludes = _parse_workspace_patterns(ws_yaml_path.read_text(encoding="utf-8"))
    pkg_dirs = _expand_workspace_dirs(root, includes, excludes)
    if not pkg_dirs:
        raise ValueError("DIAG-01: pnpm-workspace.yaml matched zero workspace packages")

    raw_entries, seen_names = _load_raw_packages(root.resolve(), pkg_dirs)
    group_rank = {key: idx for idx, key in enumerate(GROUP_ORDER)}
    packages = [
        WorkspacePackage(
            name=name,
            rel_path=rel_path,
            group=_classify_package_group(rel_path),
            dependencies=_extract_declared_deps(pkg_data, seen_names),
        )
        for name, rel_path, pkg_data in raw_entries
    ]
    ordered = tuple(sorted(packages, key=lambda p: (group_rank[p.group], p.name, p.rel_path)))
    edges = tuple(sorted((pkg.name, dep) for pkg in ordered for dep in pkg.dependencies))
    return WorkspaceGraph(workspace_name=workspace_name, packages=ordered, edges=edges)


def _group_buckets(graph: WorkspaceGraph) -> list[tuple[str, list[WorkspacePackage]]]:
    """Return non-empty architectural groups in fixed deterministic GROUP_ORDER."""
    declared = {pkg.name for pkg in graph.packages}
    external_names = sorted({dst for _, dst in graph.edges if dst not in declared})
    buckets: dict[str, list[WorkspacePackage]] = {key: [] for key in GROUP_ORDER}
    for pkg in graph.packages:
        buckets[pkg.group].append(pkg)
    for ext in external_names:
        buckets["external"].append(
            WorkspacePackage(name=ext, rel_path="external", group="external", dependencies=())
        )
    return [(key, buckets[key]) for key in GROUP_ORDER if buckets[key]]


def _compute_layout(
    buckets: list[tuple[str, list[WorkspacePackage]]],
) -> tuple[int, int, dict[str, tuple[int, int, int, int]], dict[str, _NodeBox]]:
    """Compute integer canvas dimensions, group rectangles, and package node boxes."""
    max_nodes = max(len(items) for _, items in buckets)
    inner_width = max(
        600,
        max_nodes * NODE_WIDTH + max(0, max_nodes - 1) * NODE_GAP_X + 2 * GROUP_PAD_X,
    )
    canvas_width = inner_width + 2 * CANVAS_PAD_X
    group_height = GROUP_PAD_TOP + NODE_HEIGHT + GROUP_PAD_BOTTOM

    group_rects: dict[str, tuple[int, int, int, int]] = {}
    node_boxes: dict[str, _NodeBox] = {}
    cur_y = HEADER_HEIGHT
    for key, items in buckets:
        group_rects[key] = (CANVAS_PAD_X, cur_y, inner_width, group_height)
        row_width = len(items) * NODE_WIDTH + max(0, len(items) - 1) * NODE_GAP_X
        start_x = CANVAS_PAD_X + (inner_width - row_width) // 2
        node_y = cur_y + GROUP_PAD_TOP
        for idx, pkg in enumerate(items):
            node_x = start_x + idx * (NODE_WIDTH + NODE_GAP_X)
            node_boxes[pkg.name] = _NodeBox(
                x=node_x, y=node_y, width=NODE_WIDTH, height=NODE_HEIGHT, group=key
            )
        cur_y += group_height + GROUP_GAP_Y

    canvas_height = cur_y - GROUP_GAP_Y + FOOTER_HEIGHT
    return canvas_width, canvas_height, group_rects, node_boxes


def _render_same_row_edge(
    src_box: _NodeBox, dst_box: _NodeBox, x1: int, x2: int
) -> str:
    if abs(src_box.x - dst_box.x) > NODE_WIDTH + NODE_GAP_X:
        y_base = src_box.y + src_box.height
        return f"M {x1} {y_base} C {x1} {y_base + 18}, {x2} {y_base + 18}, {x2} {y_base}"
    edge_x1, edge_x2 = (
        (src_box.x, dst_box.x + dst_box.width)
        if src_box.x > dst_box.x
        else (src_box.x + src_box.width, dst_box.x)
    )
    y = src_box.y + src_box.height // 2
    return f"M {edge_x1} {y} L {edge_x2} {y}"


def _render_edge_path(
    src_box: _NodeBox,
    dst_box: _NodeBox,
    out_slot: int,
    out_total: int,
    in_slot: int,
    in_total: int,
) -> str:
    """Compute a deterministic SVG path connecting dependent src_box to dependency dst_box."""
    x1 = src_box.x + (src_box.width * (out_slot + 1)) // (out_total + 1)
    x2 = dst_box.x + (dst_box.width * (in_slot + 1)) // (in_total + 1)
    if src_box.y == dst_box.y:
        return _render_same_row_edge(src_box, dst_box, x1, x2)
    y1, y2 = (
        (src_box.y, dst_box.y + dst_box.height)
        if src_box.y > dst_box.y
        else (src_box.y + src_box.height, dst_box.y)
    )
    mid_y = (y1 + y2) // 2
    return f"M {x1} {y1} C {x1} {mid_y}, {x2} {mid_y}, {x2} {y2}"


def _xml_attr(value: str) -> str:
    return xml_escape(value, {'"': "&quot;"})


def _slug_id(name: str) -> str:
    slug = re.sub(r"[^A-Za-z0-9._-]+", "-", name).strip("-")
    return slug or "pkg"


def _render_edges_svg(edges: tuple[tuple[str, str], ...], boxes: dict[str, _NodeBox]) -> list[str]:
    """Render deterministic SVG <path> elements for all workspace dependency edges."""
    out_edges: dict[str, list[str]] = {}
    in_edges: dict[str, list[str]] = {}
    for src, dst in edges:
        out_edges.setdefault(src, []).append(dst)
        in_edges.setdefault(dst, []).append(src)

    lines = ['  <g id="edges" fill="none" stroke="#475569" stroke-width="1.6">']
    for src, dst in edges:
        d = _render_edge_path(
            boxes[src],
            boxes[dst],
            out_slot=out_edges[src].index(dst),
            out_total=len(out_edges[src]),
            in_slot=in_edges[dst].index(src),
            in_total=len(in_edges[dst]),
        )
        lines.append(
            f'    <path class="edge" data-from="{_xml_attr(src)}" data-to="{_xml_attr(dst)}" '
            f'd="{d}" marker-end="url(#arrow)" />'
        )
    lines.append("  </g>")
    return lines


def _render_package_svg(
    pkg: WorkspacePackage, box: _NodeBox, n_fill: str, n_stroke: str
) -> list[str]:
    """Render one workspace package node inside its architectural group."""
    cx = box.x + box.width // 2
    id_source = f"external-{pkg.name}" if pkg.group == "external" else pkg.rel_path
    return [
        (
            f'    <g class="package" id="pkg-{_xml_attr(_slug_id(id_source))}" '
            f'data-package="{_xml_attr(pkg.name)}" data-path="{_xml_attr(pkg.rel_path)}" '
            f'data-group="{box.group}">'
        ),
        (
            f'      <rect x="{box.x}" y="{box.y}" width="{box.width}" height="{box.height}" '
            f'rx="8" fill="{n_fill}" stroke="{n_stroke}" stroke-width="1.6" />'
        ),
        (
            f'      <text x="{cx}" y="{box.y + 25}" text-anchor="middle" font-size="13" '
            f'font-weight="600" fill="#0f172a">{xml_escape(pkg.name)}</text>'
        ),
        (
            f'      <text x="{cx}" y="{box.y + 44}" text-anchor="middle" font-size="11" '
            f'fill="#475569">{xml_escape(pkg.rel_path)}</text>'
        ),
        "    </g>",
    ]


def _render_group_svg(
    key: str,
    packages: list[WorkspacePackage],
    rect: tuple[int, int, int, int],
    boxes: dict[str, _NodeBox],
) -> list[str]:
    """Render one architectural layer group and its workspace package nodes."""
    title, g_fill, g_stroke, n_fill, n_stroke = GROUP_META[key]
    gx, gy, gw, gh = rect
    gate_attr = ' data-gate="PURE-01"' if key in PURE_GROUPS else ""
    lines = [
        f'  <g id="group-{key}" data-group="{key}"{gate_attr}>',
        (
            f'    <rect x="{gx}" y="{gy}" width="{gw}" height="{gh}" rx="12" '
            f'fill="{g_fill}" stroke="{g_stroke}" stroke-width="1.8" />'
        ),
        (
            f'    <text x="{gx + 16}" y="{gy + 24}" font-size="13" font-weight="700" '
            f'fill="{g_stroke}">{xml_escape(title)}</text>'
        ),
    ]
    for pkg in packages:
        lines.extend(_render_package_svg(pkg, boxes[pkg.name], n_fill, n_stroke))
    lines.append("  </g>")
    return lines


def _render_svg_preamble(workspace_name: str, width: int, height: int) -> list[str]:
    return [
        '<?xml version="1.0" encoding="UTF-8"?>',
        (
            f'<svg xmlns="http://www.w3.org/2000/svg" width="{width}" height="{height}" '
            f'viewBox="0 0 {width} {height}" role="img" '
            f'aria-label="{_xml_attr(workspace_name)} workspace architecture diagram">'
        ),
        "  <defs>",
        (
            '    <marker id="arrow" viewBox="0 0 10 10" refX="9" refY="5" '
            'markerWidth="7" markerHeight="7" orient="auto-start-reverse">'
        ),
        '      <path d="M 0 1 L 10 5 L 0 9 z" fill="#475569" />',
        "    </marker>",
        "  </defs>",
        "  <style>",
        "    text { font-family: -apple-system, BlinkMacSystemFont, 'Segoe UI', Helvetica, Arial, sans-serif; }",
        "  </style>",
        f'  <rect x="0" y="0" width="{width}" height="{height}" fill="#ffffff" />',
        (
            f'  <text x="{CANVAS_PAD_X}" y="34" font-size="18" font-weight="700" fill="#0f172a">'
            f"{xml_escape(workspace_name)} — Workspace Package Architecture</text>"
        ),
        (
            f'  <text x="{CANVAS_PAD_X}" y="54" font-size="12" fill="#475569">'
            "Generated from pnpm-workspace.yaml and package.json (DIAG-01; do not hand-edit)</text>"
        ),
    ]


def render_architecture_svg(graph: WorkspaceGraph) -> str:
    """Render a WorkspaceGraph into deterministic standalone SVG XML (no timestamps)."""
    buckets = _group_buckets(graph)
    width, height, group_rects, boxes = _compute_layout(buckets)
    lines = _render_svg_preamble(graph.workspace_name, width, height)
    for key, packages in buckets:
        lines.extend(_render_group_svg(key, packages, group_rects[key], boxes))
    lines.extend(_render_edges_svg(graph.edges, boxes))
    lines.append(
        f'  <text x="{CANVAS_PAD_X}" y="{height - 18}" font-size="11" fill="#64748b">'
        "Legend: Arrow A -&gt; B means package A depends on package B. "
        "PURE-01 groups hold DOM-only packages with zero consumer coupling.</text>"
    )
    lines.append("</svg>")
    return "\n".join(lines) + "\n"


def render_repo_architecture_svg(root: Path) -> str:
    """Read workspace manifests at root and render their deterministic SVG diagram."""
    return render_architecture_svg(parse_workspace_manifests(root))


def write_architecture_diagram(root: Path, output_rel: str = DEFAULT_DIAGRAM_REL_PATH) -> Path:
    """Generate and write docs/diagrams/architecture.svg deterministically."""
    svg_text = render_repo_architecture_svg(root)
    output_path = root / output_rel
    if output_path.is_symlink():
        raise ValueError(f"DIAG-01: {output_rel} must be a regular file, not a symlink")
    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_bytes(svg_text.encode("utf-8"))
    return output_path


def _extract_svg_summary(svg_bytes: bytes) -> tuple[set[str], set[tuple[str, str]]] | None:
    """Extract declared package names and dependency edges from SVG for drift messages."""
    try:
        root_el = ET.fromstring(svg_bytes)
    except ET.ParseError:
        return None
    packages = {
        el.attrib["data-package"]
        for el in root_el.iter()
        if "data-package" in el.attrib
    }
    edges = {
        (el.attrib["data-from"], el.attrib["data-to"])
        for el in root_el.iter()
        if "data-from" in el.attrib and "data-to" in el.attrib
    }
    return packages, edges


def _describe_drift(committed: bytes, fresh: bytes) -> str:
    """Return a concise human-readable reason why committed SVG differs from fresh render."""
    old_summary = _extract_svg_summary(committed)
    new_summary = _extract_svg_summary(fresh)
    if old_summary is None or new_summary is None:
        return "committed SVG differs from fresh render (invalid or hand-edited XML)"
    old_pkgs, old_edges = old_summary
    new_pkgs, new_edges = new_summary
    notes: list[str] = []
    if added := sorted(new_pkgs - old_pkgs):
        notes.append(f"added packages: {', '.join(added)}")
    if removed := sorted(old_pkgs - new_pkgs):
        notes.append(f"removed packages: {', '.join(removed)}")
    if added_edges := sorted(new_edges - old_edges):
        notes.append("added dependencies: " + ", ".join(f"{a}->{b}" for a, b in added_edges))
    if removed_edges := sorted(old_edges - new_edges):
        notes.append("removed dependencies: " + ", ".join(f"{a}->{b}" for a, b in removed_edges))
    if not notes:
        return "SVG contents differ from fresh render (hand-edited or formatting drift)"
    return "; ".join(notes)


def check_architecture_diagram(root: Path, diagram_rel: str = DEFAULT_DIAGRAM_REL_PATH) -> list[str]:
    """Verify committed docs/diagrams/architecture.svg equals a fresh manifest render."""
    try:
        fresh_bytes = render_repo_architecture_svg(root).encode("utf-8")
    except (TypeError, ValueError) as exc:
        return [str(exc)]

    diagram_path = root / diagram_rel
    if diagram_path.is_symlink():
        return [f"DIAG-01: {diagram_rel} must be a regular file, not a symlink"]
    if not diagram_path.is_file():
        return [
            f"DIAG-01: {diagram_rel} is missing; run 'make gen-arch-diagram' to generate it"
        ]

    committed_bytes = diagram_path.read_bytes()
    if committed_bytes != fresh_bytes:
        reason = _describe_drift(committed_bytes, fresh_bytes)
        return [
            (
                f"DIAG-01: {diagram_rel} is out of date with workspace manifests ({reason}); "
                "run 'make gen-arch-diagram' and commit the regenerated file"
            )
        ]
    return []
