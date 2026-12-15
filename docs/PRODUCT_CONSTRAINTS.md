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

## 7. The terminal

The terminal is a real shell on a real pseudo terminal, not a command runner
pretending to be one. Five rules bound it, and each is enforced in code:

- **The folder is the box.** The shell starts in the terminal folder, and `HOME`
  points there too, so a tool that writes to `~` writes inside the box.
- **Limits before the first command.** When limits are available the shell is
  moved into a cgroup that carries a memory limit and a process limit, and a
  limit that does not read back is a refusal. With no cgroup the terminal
  reports that it cannot run rather than running without a limit.
- **The network and the outside need a person.** A command that reaches the
  network, or that reads or writes outside the folder, becomes a request in the
  interface. The intelligence layer can ask for it and cannot answer for the
  person.
- **The machine itself is off limits.** Privilege, mounts, kernels, whole-disk
  writes and power are refused, and no approval changes that.
- **Everything is logged locally.** Each command, the decision, the exit code and
  the output size go to a local log that rotates at one megabyte.

The classification reads the command text, so it is a policy and not a kernel
boundary; it fails towards asking, and the folder plus the cgroup are the
enforcement that does not depend on reading text well.

## 8. The kernel walls around the terminal

The text policy is a first warning. The wall is bubblewrap, and it is proven
before the terminal is allowed to run a single command:

- a new user, pid, mount, network, ipc, uts and cgroup namespace per session;
- a root built from `/usr`, `/bin`, `/sbin`, `/lib`, `/lib64` and `/etc`, all
  read-only, plus a private `/dev`, `/proc` and `/tmp`;
- the working folder is the only writable mount, and the person's home is never
  mounted at all;
- capabilities are dropped, and the process dies with the app that started it.

The probe starts a shell inside those walls and checks them from the inside: the
folder is writable, `/usr` and `/etc` are not, `/home` and `/root` hold nothing,
and a connection to a public address fails. A bubblewrap that exists but does
not hold up in the probe counts as no isolation, and the terminal refuses to run.

The adversarial tests run with the policy skipped on purpose, so a refusal there
is the kernel's: escapes through the filesystem, a symlink out of the folder, a
mount, and a network connection are all refused by the kernel.

## 9. Settings, and the key the person brings

MOMO ships with no key and no account. The person brings their own model
provider and their own key, and the settings application stores them on the
device:

- `settings.json` holds the provider, the model name and the time zone, written
  with mode 0600 in a directory only this user can enter.
- `secrets/<provider>.key` holds the API key, written 0600, and nothing in the
  interface ever reads it back: the state says a key is present, never what it
  is, and no response, log or settings file contains it.
- A path that cannot be made private is a refusal rather than a saved key,
  because a key on a readable path is not stored, it is leaked.
- No key is compiled into the app, committed to the repository, or shipped in an
  APK. The build carries none, and the first run has none.

## 10. The home screen and its search

The first screen is a launcher, and its search is local:

- it looks at the system applications, by Arabic name, English name and a few
  keywords, and at the file area the device owns, by file name;
- it never follows a symbolic link and never leaves the file folder, walks at
  most four levels deep and scans at most four thousand entries;
- a query over 120 characters returns nothing, results are capped at twenty, and
  there is no network call and no index kept anywhere but the device.

## 11. Mail

Mail is the first application that talks to a server on the person's behalf, so
it carries the same discipline as the terminal:

- the account and its password live on the device: `accounts.json` and one 0600
  password file per account, inside a 0700 directory, never echoed in a
  response and never written to a log;
- a connection happens only when the person presses a button, over TLS, with a
  twenty second timeout, to the server stored for that account;
- the read is headers only (sender, subject, date), at most fifty messages and
  at most half a megabyte, so a list never becomes a bulk download;
- nothing polls, nothing syncs in the background, and no message body is fetched
  in this version.

## 12. Photos and sound

The gallery reads the same file area the file manager does, and nothing else:

- it lists only files whose extension is an image or an audio type it knows, at
  most two hundred entries, four levels deep, never following a symbolic link;
- it serves a file only from inside that tree, only for those extensions, and
  with a content type it chose from its own short list rather than one the file
  claims;
- a file larger than thirty-two megabytes is refused rather than streamed, and
  the content security policy allows media from this origin only;
- nothing is uploaded, nothing is transcoded, and nothing leaves the device.

## 13. The device screen

The settings screen reports the machine it runs on, and nothing about it leaves
the device:

- the file area's used and free space, and how many files it holds, counted
  within a bound rather than by trusting an index;
- the network interfaces the kernel lists, and whether each one is up, read from
  `/sys/class/net` and never by opening a socket;
- the battery, when the kernel reports one;
- no connection is opened to produce any of these numbers.

## 14. Mail passwords at rest

A password on disk is a password in every backup and every dump, so it is not
stored as text:

- the password is sealed with AES-256-GCM under a device key: the platform
  keystore when the hosting shell supplies one, otherwise a 0600 key file in a
  0700 directory, and when neither is available storing is refused rather than
  falling back to plaintext;
- the file holds an envelope (version, algorithm, nonce, ciphertext), and a
  file written before sealing existed is read once and sealed on the way out;
- no password, and nothing from the socket, the library or the server's own
  error text, reaches a log, an API response or a message the person sees;
- a failed sign-in says one fixed sentence, "فشل الدخول", and the page tells the
  person to use an app-specific password rather than their main one.

## 15. Notifications

A notice is how a system application tells the person that something finished or
went wrong:

- the list is bounded at fifty, newest first, and lives in this process; nothing
  is written to disk and nothing is sent anywhere;
- a notice is plain text, and the page renders it as text, so a notice can never
  become markup or a script;
- a notice carries its source, its level and its time, and the person can remove
  one or clear them all;
- posting is a local write like any other: it needs the page's own header, so a
  page on another origin cannot post into the list.

The interface posts a notice itself when something a person should know about
happens, so the list is not something the person has to fill in by hand:

- a command that exits nonzero, or that is stopped for running too long, posts a
  warning with the exit code and nothing else;
- a terminal that cannot run at all posts an error saying so;
- a command that was refused, or that is waiting for a yes, posts nothing: the
  person is already looking at that answer on the terminal page;
- mail that fails to load, and an account that fails to save, post the same fixed
  sentence the page shows. A notice never carries the reason a library gave, and
  never carries a password or any part of the account it was about.

A notice is written after the answer goes out, and a failure to post one never
fails the request that caused it: the person's action is never held up by the
list.

## 16. The calendar

The calendar holds what the person wrote down, and nothing else:

- an event is a title, a start, a length and an optional place; there is no
  invite, no attendee, no account and no sync, and nothing leaves the device;
- a start is stored exactly as the person typed it, on their own wall clock, so
  an event never moves because this device guessed a zone wrong;
- the file is `calendar.json` in the private area, written whole and replaced at
  once, with mode 0600 in a 0700 folder; a write that cannot be made private is
  refused;
- a file that cannot be read is reported as unreadable and is never treated as
  empty, because an empty list would be a lie the next write makes permanent; one
  malformed entry inside a readable file is skipped instead of taking the list
  down;
- the list is bounded at two hundred events, and a refusal says why in the
  person's own language.

## 17. Contacts

The address book is the owner's, and it stays on the device:

- a contact is a name, a phone number, an email address and a note; nothing here
  reads the phone's own address book, looks a number up on a server, or sends
  anything anywhere;
- a number must look like a number (a leading `+`, digits, spaces, dashes and
  brackets, at least three digits) and an address must have the shape of one; a
  refusal names what is wrong in Arabic;
- the file is `contacts.json` beside the calendar, written whole and replaced at
  once, 0600 in a 0700 folder, and a write that cannot be made private is refused;
- the same honesty as the calendar: an unreadable file is reported and never
  treated as empty, and one malformed entry is skipped rather than taking the
  whole list down;
- the list is bounded at three hundred contacts, and search reads only this file.

## 18. The camera

The camera is open only when the person opened it, and a still stays where they can
see it:

- the page asks the browser for the camera on the person's own press, shows the
  preview, and stops every track when they close it or leave the page; nothing
  captures in the background;
- a capture arrives as a data URL and must be a base64 JPEG or PNG whose first
  bytes really are that format. A claim in the header is not enough, the payload
  is capped at eight megabytes, and the file name is made from this device's
  clock, never from anything the caller sent;
- the still is written into the folder the gallery already reads, with mode 0600,
  so the photo appears in the gallery with no second copy anywhere;
- one route reads a larger body than the rest of the interface (twelve megabytes),
  because a still is not a form; every other route keeps the eight-kilobyte cap.

## 19. The calculator

The calculator reads arithmetic, and never runs anything:

- `eval` is not used anywhere in this project, and the calculator does not start:
  the expression is split into numbers and operators here, and a small parser
  folds them with the usual precedence, brackets and `**`;
- anything that is not a digit, a point, an operator, a bracket or a space is
  refused before any arithmetic happens, so a name, a call or a quote can never
  reach a parser that would try to run it;
- the expression is capped at two hundred characters and the brackets at twenty
  levels; a division or a remainder by zero, a result that is not finite, and an
  exponent over a thousand are all refused with a sentence in Arabic;
- nothing is stored and nothing leaves the device: the history on the page is the
  page's own memory, and it is gone when the page is.

## 20. Notes

A note is the owner's text, and it stays text:

- a note is a title and a body in `notes.json` beside the calendar and the
  contacts: whole-file write, atomic replace, 0600 in a 0700 folder, and a write
  that cannot be made private is refused;
- the body is capped at two thousand characters because a note travels inside the
  interface's eight-kilobyte request, and a cap that the transport cannot carry
  would be a promise the interface breaks;
- saving with an id replaces that note and keeps its place in the file; saving
  without one adds a new note, and the list is bounded at two hundred;
- the same honesty as the calendar and the contacts: an unreadable file is
  reported and never treated as empty, and one malformed entry is skipped rather
  than taking the whole list down;
- a note is plain text and the page sets it as text, so a note can never become
  markup or a script.

## 21. Music

The player plays what the device already holds:

- the list comes from the same media service the gallery uses, filtered to audio,
  and the bytes come from the same serving route: the player adds no second way to
  reach a file, and no second place a file could hide;
- a track is served with a content type chosen from a short list by extension,
  never one the file claims for itself, and never from outside the file area;
- nothing is fetched from the network, nothing is scrobbled, and nothing about
  what was played leaves the device;
- the player keeps its own state: what is playing, what is next, and whether to
  repeat are the page's memory, and they go when the page goes.

## 22. The installer

The installer finds a package, checks it, and stages it. It does not install one:

- installing an Android package is the platform's job, and this device has no
  Android layer yet. The page says that in words, and no part of the interface
  claims an install happened;
- a package is only offered when it is under the file area and ends in `.apk`;
  staging copies it after checking that the first bytes really are a zip archive
  (an Android package is one), that the file is not empty, and that it is under
  three hundred megabytes;
- a staged package goes into `~/.momo/install/`, which is 0700, with the file at
  0600; a copy that cannot be made private is refused;
- the list is bounded at a hundred packages and the walk at three levels, never
  following a symbolic link;
- when the Android layer arrives it takes the staged file. Until then a staged
  package is exactly that: staged, and the page says so on every row.

## 23. Android is optional

Android is a layer the owner turns on, not a foundation:

- the system ships without Google services and runs whole without Android; the
  layer is off by default, and a start is refused while it is off;
- an Android image is downloaded at first use with the owner's agreement; it is not
  part of the system image, and a container description without one is refused
  rather than invented;
- the container is capped by the kernel (cgroup v2 memory and cpu), reaches out
  through a NAT network and nothing reaches in, and gets at most one shared folder;
- the layer is built in phases, and each phase says what it does not do. Phase 1
  reads the host's capabilities and describes the container; it starts nothing, and
  `docs/ANDROID_COMPAT.md` records the line between what is proven and what is a
  plan.
- an image is downloaded only after the owner says yes, over https, and only when
  the bytes match the sha256 in the plan; a mismatch is deleted and reported, and a
  second start verifies the file it already has instead of fetching it again.
- the Android screen reports the layer's real state: off, which kernel pieces are
  missing, whether a source is recorded, and the exact sentence a start would fail
  with. It never says a container ran or an image arrived, and recording a source is
  not a download.
- the two commands that would start the container run only after four gates: the
  layer is on, the kernel is ready, an image is on disk, and that image matches the
  sha256 of its plan. The command is handed to an executor, so the test suite watches
  the argv without ever starting a container.
- recording an image source is not a yes to downloading it: the download needs a
  second, explicit confirmation of its own, the layer must be on, and the kernel must
  be ready before a byte moves. The image lands at 0600 and is recorded only when it
  matches its hash.
- the Waydroid images are pinned in one place — filename, size, sha256, official
  index, published url, the image inside, and the `.datetime` the pin came from — and
  a pin is checked against the channel rather than trusted. "Newest" is decided by
  `.datetime`, never by an array's order, because the published index has been served
  in more than one order.
- assembling a rootfs has three named levels and the code says which one it did: a
  plan of commands for the root path, an unprivileged `debugfs` assembly that really
  runs but does not restore ownership, and a boot that needs a Linux guest with
  binderfs and root. An assembled tree is never called a bootable one, and the
  acceptance path is an x86_64 Linux guest, not the owner's phone. A wrong hash or size stops the pipeline before any
  unpacking; only the pinned member is ever written out of an archive, at 0600 in a
  0700 folder; and the rootfs assembly exists as a plan of commands, not as a run.
