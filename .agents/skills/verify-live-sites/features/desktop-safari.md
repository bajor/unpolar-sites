# Desktop macOS Safari Live Verification

## Sub-features

- Automatic probe injection into an open Desktop macOS Safari tab matching the
  filter's declared `https://` hosts.
- Verification against the user's live logged-in Desktop Safari session without
  clearing cookies, modifying page content, or storing post text.
- Recording a sanitized `targets.desktop` proof bound to `filter_tree_sha256`,
  `probe_sha256`, and a single-use `nonce`.

## How to get to it (user POV)

1. Open Desktop Safari on the physical Mac and navigate to the live page for
   the surface under test (for example `https://x.com/home` for `feed`, a live
   status thread for `thread`, `https://www.instagram.com/` for `feed`, a post
   permalink for `permalink`, and expanded comments for `comments`).
2. Ensure Safari's `Develop -> Allow JavaScript from Apple Events` is enabled.
3. Run `pnpm run build` so compiled `dist/` matches the committed filter code.

## Driving it with `verify_live_sites.py`

```sh
python3 .agents/skills/verify-live-sites/scripts/verify_live_sites.py run-desktop \
  --filter plugin:x --surface feed
```

Pass `--working-tree` only while iterating before committing; commit first and
re-run without `--working-tree` so the receipt matches `HEAD` for `pre-push`.

## Gotchas

- `run-desktop` inspects the first open Safari tab whose URL matches one of the
  filter's declared hosts; if multiple tabs for the same host are open on
  different surfaces (e.g., feed and thread), close or navigate the earlier tab
  so the intended surface is tested.
- If Desktop Safari is closed or `AllowJavaScriptFromAppleEvents` is disabled,
  `run-desktop` fails closed rather than falling back to `happy-dom`.
