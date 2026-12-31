# Physical Mobile iPadOS/iOS Safari Live Verification

## Sub-features

- Live hardware verification via `xcrun devicectl list devices --json-output`,
  requiring `reality == "physical"`, `pairingState == "paired"`, and selecting
  one physical mobile device in priority order (`iPhone Air` `iPhone18,4`
  first, falling back to `iPad Air M3` `iPad15,3` per `ADR-0099`).
- Single-use challenge nonce (`prepare-mobile`) paired with an auto-copying
  one-line Mobile Safari Web Inspector bundle and strict validation
  (`record-mobile`).
- Runtime verification that the probe executed in Mobile Safari WebKit
  (`safari-webkit` with mobile UA or touch capability), rejecting desktop or
  simulator substitution.

## How to get to it (user POV)

1. Unlock the physical iPad or iPhone (paired over USB or local network with
   Web Inspector enabled in Settings -> Apps -> Safari -> Advanced).
2. Open the live target site in Mobile Safari on the device and navigate to the
   surface under test.
3. On the Mac, open `Safari -> Develop -> <Device> -> <Tab>` to attach Web
   Inspector Console.

## Driving it with `verify_live_sites.py`

```sh
python3 .agents/skills/verify-live-sites/scripts/verify_live_sites.py prepare-mobile \
  --filter plugin:instagram --surface comments --copy-probe

# Paste into the iPad/iPhone Web Inspector Console and press Enter.
# The probe invokes copy(...) on the sanitized JSON result.

python3 .agents/skills/verify-live-sites/scripts/verify_live_sites.py record-mobile \
  --filter plugin:instagram --surface comments --from-clipboard
```

Optionally pass `--device-class ipad` or `--device-class iphone`, or
`--result-file <path>` instead of `--from-clipboard`.

## Gotchas

- iPadOS Mobile Safari often reports a `Macintosh` User-Agent string when
  "Request Desktop Website" is active; `live_probe_builder.mjs` detects mobile
  via both UA tokens and `navigator.maxTouchPoints > 1`.
- Never substitute an iOS Simulator, `happy-dom`, or Desktop Safari output for
  `record-mobile` — `devicectl` and runtime checks reject both.
- Never paste or commit raw page HTML, post text, handles, cookies, or device
  UDIDs; only the sanitized count-only JSON output is recorded in the local
  cache receipt.
