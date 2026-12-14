# Product constraints

These are the owner's constraints on MOMO. They are not preferences: every slice
is built to satisfy them from its first commit, and a slice that cannot is not
merged.

## 1. A general product, not one phone

MOMO is meant to be published and used by other people. No decision may bind the
project to one device model, one Android release, or the maintainer's hardware.
Anything device-specific is configuration or a runtime probe, never a build-time
requirement.

## 2. Runs on old and new Android alike

- A low `minSdk`, a small artifact, and no mandatory modern API.
- A newer capability is optional and detected at run time; its absence must
  leave the product working, not refusing to start.
- The interface must render on the WebView an old device ships: no CSS custom
  properties, no CSS grid, no `fetch`, no arrow functions, no `async`/`await` in
  the shipped assets. `tests/test_ui_server.py` fails the build if any of those
  appear.

## 3. The intelligence belongs to the owner of the install

Each user brings their own model and their own key. There is no central key, no
account on a MOMO server, and no single-provider lock-in:

- the provider is configuration, and any OpenAI-compatible endpoint is usable;
- the key is read at run time from the user's own environment, settings or
  vault, never shipped in the product and never committed;
- no test requires a key, and a missing key fails closed with a message naming
  the variable rather than calling an endpoint without credentials.

## 4. Free first

The first version runs on a free model. Moving to a paid model is the owner's
decision once the idea is proven, so nothing may assume a paid tier, a billing
account, or a metered quota.

## 5. The Linux layer is optional

The Linux runtime and the terminal sit on top of a device that already works.
They are enabled when the device can support them, and the core product runs
without them. A device that cannot host the layer is a supported device with
fewer features, not an unsupported one.

## 6. Network rules for the browser

The browser is the first component that needs the network, so the rules live in
`intelligence/net/policy.py` and every caller shares them:

- **User-initiated navigation only.** Nothing loads an address the person did
  not ask for, and the intelligence layer has no path into the browser that
  skips the same call the interface makes.
- **No local or private addresses, ever.** Loopback, private ranges, link-local,
  carrier-grade NAT, multicast, reserved and unspecified addresses are refused,
  and a host is refused when *any* address it resolves to is one of those. A
  redirect is checked again, so a public host cannot bounce a request into the
  device.
- **No `file://` or any other scheme.** `http` and `https` only, on the ordinary
  web ports.
- **Nothing that arrives is executed.** Responses are capped in bytes, only
  textual page types are accepted, and the reader strips script, style and
  markup before anything is shown.
- **No automatic downloads.** Downloads are not implemented in this version;
  when they arrive they go to the isolated file area and are never executed.
- **History stays on the device, in memory, bounded.** It is never written to
  disk and never sent anywhere.
