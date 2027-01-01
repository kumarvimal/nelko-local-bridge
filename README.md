# Nelko Local Bridge

Run this bridge on a Mac or Linux computer near the P21. Open its private local link in Safari on
an iPhone connected to the same network. Printing needs no Nelko app, account,
or internet connection after dependencies have been installed. The computer must stay
awake and the printer must stay powered on and within Bluetooth range.

The bridge is a standalone Python program with a local web interface and HTTP
printing API. [Linux installation and boot service](LINUX.md) are included. On
macOS, launch it from Terminal or `Start Labels.command`; Terminal may need its
own Bluetooth permission.

## Start on macOS

Requires Python 3.11+ and either pip or uv. Git is needed if you clone the
repository. From the checkout, choose one installation method.

With **pip**:

```sh
cd nelko-local-bridge
python3 -m venv .venv
.venv/bin/python -m pip install .
```

With **uv**:

```sh
cd nelko-local-bridge
uv venv .venv
uv pip install --python .venv/bin/python .
```

Then start the installed application the same way with either installer:

```sh
source .venv/bin/activate
nelko-bridge start
```

Dependencies are declared in `pyproject.toml`; a Python lockfile is not committed.
Once installed, the bridge runs directly from its Python environment and does
not invoke an installer.

The terminal shows a Mac link and a LAN link with the Mac's IP address. Open the
LAN link on the iPhone. The fragment in that link gives access to printing and local history; keep
the link private. Safari remembers it on that device. Bookmark the full link.
Stop the bridge with Ctrl-C. It does not install a background service.
After installing the application, you can also double-click `Start Labels.command` to
run it in Terminal. If another copy is running, stop that copy first.

1. Turn the P21 on. Fully close the Nelko app so it releases Bluetooth.
2. Click **Connect**. If several P21s are nearby, use **Find printers** and select yours.
3. macOS may ask for Bluetooth or Local Network access. Allow the terminal app
   running the bridge. You can also enable it under System Settings → Privacy &
   Security → Bluetooth / Local Network. If macOS Firewall asks, allow incoming
   connections for this local server.
4. Enter label text, or choose **Upload** or **Library** for an image. Check the preview and paper dimensions, then print.

When connected, the printer card replaces **Connect** with the reported printer
state, battery and roll details, plus a **Disconnect** action. Visible pages refresh
status about every three seconds, including detecting a lost Bluetooth link.
During a job the card shows **Sending label…**; afterwards it reads the device's
**Busy**, **Ready**, or error state. The P21 has no physical print-completion
acknowledgement, so sending a label is not treated as proof that it finished.
Status commands wait until the bitmap transfer is over.

**Disconnect** releases Bluetooth without forgetting the selected printer. Polling
does not reconnect it; use **Connect** when you want to print again. Disconnect is
unavailable during a label transfer. Other open pages see the shared connection
state too. If the bridge was already running when you updated the source, restart
it and refresh the page to load the new printer controls.

The default roll is 14 × 40 mm, with a 5 mm gap. A readable roll tag updates
the width and length when you connect. Set the gap to match your actual labels.
The P21 head is 96 dots wide (about 12 mm), even with a wider roll.

If the printer cannot be found, disconnect other devices and restart it. Its
Bluetooth LE interface may not advertise while a Bluetooth Classic connection
is active. A blue indicator can mean a Bluetooth link is already open. If closing
the Nelko app does not release it, temporarily switch Bluetooth off in iPhone
Settings, then restart the printer. Wi-Fi can stay on for browser printing.
The selected printer and private token are remembered in your user configuration
file: `~/Library/Application Support/nelko-local-bridge/state.json` on macOS, or
`$XDG_CONFIG_HOME/nelko-local-bridge/state.json` on Linux (default
`~/.config/nelko-local-bridge/state.json`). Use **Find printers** to change it. A Mac IP address may change when it reconnects
to Wi-Fi; restart the bridge to see the current link.

Use `nelko-bridge scan` for discovery without connecting or printing.
Use `caffeinate -i nelko-bridge start` to keep the Mac awake while the bridge runs.
Closing a laptop lid may still suspend it. The bridge does not change the P21's
own automatic power-off setting.

## Style and preview text

Choose **Text & images** and type directly in the visual editor. The exact
monochrome print preview stays beside the editor on desktop and pinned above it
on mobile while you scroll through the controls. The editor responds immediately;
the printer preview updates shortly afterwards and remains the final print result.

Choose Sans serif, Serif or Monospace, font size, alignment and line spacing for
the whole label. Select text or start typing to apply bold, italic or underline
with the toolbar. Undo and redo work with buttons and standard keyboard shortcuts.
Enter adds a paragraph; Shift-Enter adds a line break.

Leave **Font size (pt)** empty for automatic fitting, or enter 6–72 points for a
fixed size. A fixed size is never silently shrunk: if it does not fit, the preview
explains how to fix it and printing stays disabled. Small labels usually need
smaller sizes, especially with multiple lines. History reprints preserve the
formatted bitmap exactly.

The CLI accepts the same formatting for `preview` and `print`:

```sh
nelko-bridge preview --text 'Storage box' --font-size 12 --bold --align left
nelko-bridge print --text 'Kitchen' --font-family serif --italic --underline
```

The text API accepts `font_family` (`sans` / `serif` / `mono`), `font_size` (0 for
auto fit, or 6–72 points), `bold`, `italic`, `underline` (booleans), `text_align`
(`left` / `center` / `right`), and `line_spacing` (0–20 printer dots of extra line
gap; CLI: `--line-spacing`). Defaults are sans, automatic size, plain text,
center alignment, and a 3-dot gap. macOS uses the local Arial, Times New Roman
and Courier New fonts; Linux uses DejaVu from `fonts-dejavu-core`.

## Typed emoji

Type or paste emoji directly into text, for example `🦁 lion`, `👍🏽` or `👩‍🚀`.
The preview and printer use bundled monochrome OpenMoji 17.0 artwork, including
flags, skin-tone variants and joined emoji sequences. Emoji scale with the text
size and work in the web editor, CLI and API, including text mixed with library
images. No system emoji font or internet connection is needed while printing.
The editor may show your device's colored emoji; the print preview shows the
exact black-and-white result. Coverage follows the bundled OpenMoji release.

All emoji artwork is by [OpenMoji](https://openmoji.org/), licensed under CC BY-SA
4.0. [Attribution and source](src/nelko_local_bridge/assets/NOTICE.txt),
[release metadata](src/nelko_local_bridge/assets/emoji.json) and the
[full license](src/nelko_local_bridge/assets/OPENMOJI-LICENSE.txt) are included.

## Mix library images with text

Place the cursor in the editor and choose **+ Image**. Selecting a library image
inserts it inline and closes the picker. You can type before, between and after
images, including layouts such as dog → text → cat. Up to 8 images and 500 text
characters are supported, including repeated images.

Tap an image to change its individual size (3–10 mm), move it earlier/later in the
text, or remove it. The move buttons work across line boundaries. You can also
drag an image or cut and paste it at a different cursor position. Undo restores
deleted or moved content. Clear the text for images-only labels.

Images retain their requested size. Automatic text fitting preserves entered
lines where possible; fixed-size text can wrap between words. If content does
not fit, printing is disabled and the preview explains what to adjust.

The web editor sends a structured `document` to `/api/preview` and `/api/print`.
It accepts a Tiptap `doc` with `paragraph` nodes containing `text` (optional
`bold`, `italic`, `underline` marks), `hardBreak`, and `libraryImage` nodes.
An image uses `attrs: {"libraryId":"dog","sizeMm":6}`. Only bundled library IDs
are accepted; arbitrary HTML and remote image sources are not rendered.
Font, size, alignment and spacing use the same top-level settings as text labels.

For example, the following prints an image between two text runs:

```json
{"document":{"type":"doc","content":[{"type":"paragraph","content":[{"type":"text","text":"My "},{"type":"libraryImage","attrs":{"libraryId":"dog","sizeMm":6}},{"type":"text","text":" label"}]}]}}
```

The CLI and existing API also support the earlier grouped image layout:

```sh
nelko-bridge preview --text 'Pets' --add-library dog --add-library cat --icon-size 6
nelko-bridge print --text 'Kitchen' --add-library coffee --image-position after --bold
nelko-bridge preview --text '' --add-library heart --add-library star
```

The API accepts `library_ids` as an ordered list of 1–8 library IDs with optional
`text`, `image_position` (`before` / `after` / `above` / `below`; default `before`),
and `icon_size_mm` (3–10; default 6). Repeated IDs are allowed. Each image keeps
the requested size; overflow is reported before printing. For example:

```json
{"text":"Pets","library_ids":["dog","cat"],"icon_size_mm":6,"image_position":"before","bold":true}
```

History saves and reprints the exact combined bitmap. Existing standalone library
and upload modes continue to work.

## Print an image

Choose **Upload**, then select a PNG, JPEG, WebP, or GIF from your computer or
phone, or choose **Library** for 48 bundled animals, nature images, everyday
objects and familiar symbols. Search for dog, cat, heart, recycle and more, select
an image, check the preview, then use **Print label**.
The library works offline and is grouped by category. On iPhone, save HEIC photos as JPEG first. Files can be up to 5 MiB and
20 megapixels; animated files use their first frame. Original uploads are processed in
memory; history saves only the rendered label.

Use **Fit whole image** to preserve the entire picture with a small white margin,
or **Fill and crop** to cover the label. Rotation is clockwise. **Sharp** works
well for logos, line drawings, and text inside images; **Dithered** represents
photo shades with black dots. Camera orientation is applied automatically and
transparent areas become white. The preview shows the same monochrome pixels
sent to the printer. The 96-dot head works best with simple, high-contrast art.

For an offline test, choose **Library**, select **Rocket**, check the preview,
and print. The library uses unmodified black artwork from
[OpenMoji 17.0.0](https://github.com/hfg-gmuend/openmoji/tree/17.0.0), licensed under
CC BY-SA 4.0. [Attribution and source](src/nelko_local_bridge/assets/NOTICE.txt) and the
[full license](src/nelko_local_bridge/assets/OPENMOJI-LICENSE.txt) are included locally.

## Print from a command

The `nelko-bridge` entry point is installed from `[project.scripts]` in
`pyproject.toml`. Activate `.venv` as above, or prefix commands with `.venv/bin/`.
It also supports `python -m nelko_local_bridge`. Printing and status commands
read the local private token automatically and use the running bridge; previews
render locally without a running server or Bluetooth connection:


```sh
nelko-bridge status
nelko-bridge print --text 'Storage box' --copies 1
nelko-bridge preview --text 'Storage box' --output label-preview.png
nelko-bridge preview --sample
nelko-bridge print --sample
nelko-bridge library
nelko-bridge preview --library cat
nelko-bridge print --library dog
nelko-bridge preview --image ./photo.jpg --mode dither --output label-preview.png
nelko-bridge print --image ./logo.png --fit contain --rotate 90
```

Use the token from your private link and the bridge computer's current local address:

```sh
curl http://BRIDGE-IP:8765/api/print \
  -H 'X-Print-Token: TOKEN-FROM-YOUR-LINK' \
  -H 'Content-Type: application/json' \
  -d '{"text":"Storage box","width_mm":14,"length_mm":40,"gap_mm":5,"copies":1}'
```

`GET /api/status` connects if needed and queries the printer.
`GET /api/connection` refreshes an existing connection without reconnecting and
returns cached activity immediately during a transfer. `POST /api/disconnect`
releases the connection (409 if a transfer is active). `POST /api/preview` accepts the same label
JSON and returns a PNG without touching the printer. All `/api/` endpoints
require the token header. `density` defaults to 15 (range 1–15); `copies` is 1–10.
Send either `text` (including multiple lines) or `image` (base64 file bytes or a
base64 image data URL). Images accept `image_fit` (`contain` / `cover`),
`image_mode` (`threshold` / `dither`), and `image_rotation` (0 / 90 / 180 / 270).
Defaults are `contain`, `threshold`, and 0. The image file is sent directly in the
JSON; the bridge does not fetch image URLs. For example, on the bridge computer:

```sh
.venv/bin/python - <<'PYTHON'
from nelko_local_bridge.client import request
from nelko_local_bridge.image_input import encode_image_file
print(request("print", {"image": encode_image_file("logo.png"), "image_fit": "contain"}).decode())
PYTHON
```

Use **Print label** on the page instead of Safari's system Print menu; AirPrint
is not implemented.

The server listens on the local network using HTTP. Use it on your trusted home
network and do not forward its port on the router. Jobs are serialized and never
retried automatically. A successful response means Bluetooth accepted the job;
the P21 does not provide confirmation that a physical label finished printing.

## Local print history

Every successfully sent label is saved in **Print history**, including uploaded
images, library pictures and text labels. History keeps the exact monochrome
label bitmap and paper settings, without retaining original uploads or photo
metadata. It remains on the bridge computer until you delete it; previewing an
image does not save it. A history entry means the label was sent, not that the
printer confirmed a finished physical label.

Use **Reprint 1 copy** to send the same pixels at the saved size. **Delete** removes
an entry and its saved image; **Clear history** removes all entries after a
confirmation. **Load older labels** pages through history and **Refresh** picks up
jobs from other phones or the CLI. All history requests, images and deletion
operations require the private token.

History is stored in `state.history.sqlite3` beside the user state file (or the
custom state filename with `.history.sqlite3`). The database is private to the
user account. Removing history leaves the bundled library and original files on
your phone/computer untouched. If saving history fails after a print was sent,
the bridge reports a warning and keeps the response successful to avoid an
accidental duplicate print.

The API provides `GET /api/library`, `GET /api/history?limit=12&offset=0`,
`GET /api/history/{id}/image`, `POST /api/history/{id}/print` with optional
`{"copies":1}`, `DELETE /api/history/{id}`, and `DELETE /api/history`.
Label preview/print also accept `{"library_id":"dog"}` instead of text/image.

## Install the CLI independently

Install the project into a virtual environment using either pip or uv, as shown
above. Both install the `nelko-bridge` executable without development tools.
The installed package includes the web page, offline editor, sample image,
and licenses; it works from any directory after installation.

Use `nelko-bridge --help`, `nelko-bridge print --help`, or
`nelko-bridge service --help` for options. `./start.sh` and
`Start Labels.command` launch the installed application in the checkout's `.venv`.

For an existing checkout that used `.local-state.json`, stop the old bridge and
copy that file to the user configuration path above before the first new start
to preserve your private link and printer selection. Alternatively, supply
`--state-file /absolute/path/.local-state.json` to `start`, `status`, `print`,
and `service install`. Do not copy one computer's Bluetooth printer ID to another
computer; let each host select its printer.

## Development

The Tiptap editor uses plain JavaScript with a local esbuild bundle. The built
`src/nelko_local_bridge/static/` assets are included in Git, wheels and source
distributions. Running the bridge needs neither Node.js nor internet access.
When changing `frontend/`, use Node.js 20+:

```sh
npm ci
npm test
npm run build
```

Commit rebuilt static assets with their source changes. The build also collects
licenses for the bundled editor dependencies. Refresh the browser after rebuilding;
there is no separate frontend server. Python rendering changes require restarting
the bridge.

For Python development, activate `.venv` and install the `dev` extra using your
chosen installer. It includes [stool](https://github.com/kumarvimal/stool), the
development server helpers and the package build tool. Application source code
does not import these development tools.

With **pip**:

```sh
python -m pip install -e ".[dev]"
```

With **uv**:

```sh
uv pip install --python .venv/bin/python -e ".[dev]"
```

Once installed, the development commands are the same for both installers:

| Command | Action |
| --- | --- |
| `st project.setup --installer pip` | Reinstall development dependencies; use `--installer uv` for uv |
| `st project.test` | Run application checks without printing |
| `st bridge.start` | Start the local development server in the foreground |
| `st bridge.start --force` | Stop an existing bridge on the selected port and start a replacement |
| `python -m build` | Build an installable wheel and source distribution |

Use `st --list` for project tasks. The development server task wraps the
installed CLI and supports `--host`, `--port` (default 8765), and `--state-file`.
`--force` sends SIGTERM only to this user's recognized Nelko bridge processes
listening on that port, waits up to five seconds for them to exit, then starts
the replacement. It refuses to stop unrelated processes or start a replacement
if the port is still occupied. Force start requires `lsof` (included on macOS;
Ubuntu/Debian: `sudo apt-get install lsof`). Stop the foreground server with Ctrl-C.

Printer operations and Linux service management are provided by `nelko-bridge`.
For a systemd-managed server, use `nelko-bridge service restart`.

The BLE transport uses Bleak: CoreBluetooth on macOS and BlueZ/D-Bus on Linux.
Text and image rasterization use Pillow. All
fonts and page resources are local. The bridge connects only to the selected
printer and accepts local HTTP requests; it makes no internet requests.

Protocol reference: [merlinschumacher/nelko-p21-print](https://github.com/merlinschumacher/nelko-p21-print).
The implementation here uses the documented TSPL command format and conservative
20-byte BLE writes with a 15 ms pause. Each setup command, bitmap transfer, and
final PRINT command is sent separately. ESC status queries include CRLF, as
required by the tested P21 firmware 4.2.14. It does not modify firmware.
