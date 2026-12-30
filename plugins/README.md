# Bundled R1 Site Plugins

This directory holds the bundled R1 site plugin packages (`@unpolar/site-x` in
`plugins/x` and `@unpolar/site-instagram` in `plugins/instagram`).

- **`plugins/x`:** extracts bounded post text (`1200` Unicode chars / `2400`
  UTF-8 bytes) across `x.com`, `www.x.com`, `mobile.x.com`, and `twitter.com`
  (canonical domain alias `twitter.com -> x.com`).
- **`plugins/instagram`:** scoped strictly to Home feed and single-post/reel
  permalinks (`/p/<id>`, `/reel/<id>`, `/p/<id>/comments`). Text-only limits
  apply: only visible post captions and expanded comments are read (no image,
  audio, or video analysis; captionless photo/video posts emit `EmptyText`;
  truncated `... more` / `... więcej` captions are not auto-expanded; Explore,
  Reels tab, Stories, Direct, and profile grids remain `Idle`).
