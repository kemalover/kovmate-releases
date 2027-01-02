<a id="top"></a>

<p><picture><source media="(prefers-color-scheme: dark)" srcset="data/icons/kovmate-logo-text-dark.svg"><img src="data/icons/kovmate-logo-text.svg" alt="KoVMaTe" height="72"></picture></p>

# kovmate

**Version 27.01.1** · Linux + Windows · No network needed · [Türkçe](README.md)

Moves a keyboard and mouse that can switch channels between channels 1–3 through the
**USB receiver** or **Bluetooth** connection (mixed works too) on each computer; optionally it switches the **monitor
inputs** at the same time. The computers do not need to see each other.

| What it does | How it is triggered |
|---|---|
| Moves the keyboard and mouse to another computer | Screen edge / corner, hotkey, Quick Switch keys on the keyboard |
| Switches the monitor inputs (DisplayPort / HDMI) | The same triggers, or a monitor-only hotkey |

<a id="hizli-baslangic"></a>

## Quick start

1. **Prepare:** pair the keyboard and mouse with every computer (each Quick Switch key 1, 2, 3 is one computer; USB receiver or
   Bluetooth).
2. **Install:** get the latest version from the [download page](https://kemalover.github.io/kovmate-releases/), extract the
   zip into a folder on each computer; on Windows double-click `Install-Windows.cmd`, on Linux
   right-click `Install-Linux.sh` and choose **Run as a Program**. The installation page opens in the browser; press **Install**.
3. **Set up:** when installation finishes the **kovmate** app opens with the **Set up my desk** steps: this computer, the other
   computers, monitors, how to switch (screen edge, Quick Switch keys, mouse). In the last step press **Save and finish**.
   The same settings are later under **Arrange my desk** in the menu.
4. **Bring them to the other computers:** **Files and Transfer → Back up config** gives one `.json` file; on the other
   computer choose it on the **Set up my desk** screen with **Import config**.
5. **Use it:** move the pointer to the edge you defined or press a Quick Switch key; keyboard, mouse and monitors switch together.
   Home shows your desk as it is now; you can also click a monitor to switch it.

The sections below are for reference: detailed settings, the command line and the config file. If something goes wrong:
[Debugging](#hata-ayiklama).

> **Language:** the program speaks Turkish by default. For English, install with
> `bash scripts/install-linux.sh --lang en` / `scripts\install-windows.ps1 -Lang en`, or click
> **English** in the app under System → Settings. See [Language](#dil).
> The config file names (`common_config.toml` = shared config, `config_<Name>.toml` = this computer) are
> English and the config comments are Turkish by default; the settings app rewrites the comments in the chosen language.

---

<a id="icindekiler"></a>

## Contents

| Section | What's inside |
|---|---|
| **[Quick start](#hizli-baslangic)** | Install and start using it in five steps |
| **1. [Overview](#genel-bakis)** | [How it works](#nasil-calisir) |
| **2. [Installation and maintenance](#kurulum)** | [Linux](#kurulum-linux) · [Windows](#kurulum-windows) · [Updating](#guncelleme) · [Uninstalling](#kaldirma) |
| **3. [Usage](#kullanim)** | [The app (kovmate)](#ayar-uygulamasi) · [Flying clipboard](#ucan-pano) · [Managing the service](#servis) · [Keyboard/mouse commands](#cihaz-komutlari) · [Monitor commands](#monitor-komutlari) |
| **4. [Configuration](#yapilandirma)** | [Config files](#config-dosyasi) · [New computer](#yeni-bilgisayar) · [Config history](#gecmis) · [General settings](#genel-ayarlar) · [Language](#dil) · [Zones](#bolgeler) · [Hotkeys](#kisayollar) · [Quick Switch keys](#switch-keys) · [Monitors](#monitorler) |
| **5. [Problems](#sorunlar)** | [Debugging](#hata-ayiklama) · [Troubleshooting](#sorun-giderme) |

---

<a id="genel-bakis"></a>

## 1. Overview

Supported systems: Linux (Ubuntu 20.04 → 26.04, GNOME Wayland/X11; X11 and Hyprland
partially) and Windows 10/11.

<a id="nasil-calisir"></a>

### How it works

1. On each computer a small service reads the pointer position every ~30 ms and listens for
   hotkeys and receiver notifications.
2. When a trigger fires, the service sends the HID++ 2.0 command
   `CHANGE_HOST.setCurrentHost(channel-1)` to the keyboard and mouse through its own receiver.
3. The devices connect to the target channel, i.e. to that computer's receiver. The service
   running there watches its own triggers in the same way.
4. To prevent bouncing back, after a switch no new edge switch happens until the pointer has
   **left all zones**.

> **Prerequisite:** The keyboard and mouse must be paired with each computer: with its
> USB receiver (using the maker's pairing software) or over Bluetooth. Example arrangement, left to right:
> **Linux (channel 2) | Windows (channel 1) | Windows 2 (channel 3)**

<a id="bluetooth"></a>

**Bluetooth and mixed use:** When a device is connected to a computer directly over
Bluetooth, without a receiver, the service finds it through the device's own HID++ interface
(device number `0xFF`) and sends the same `CHANGE_HOST` command from there. Each
channel is paired separately, so mixed use works too: for example a USB receiver on
channel 1 (Windows) and Bluetooth on channel 2 (Ubuntu). The command is always sent from the
computer the device is connected to at that moment; each computer only has to find the device
over its own connection. A Bluetooth device disappears from a computer when it moves away and
the service finds it again within a few seconds when it comes back. To use only the receiver,
write `bluetooth = false` under `[devices]` in `config_<Name>.toml`. On Linux the udev rule was
extended for Bluetooth devices: after updating from an older version, disconnect and reconnect the device's
Bluetooth connection once. On Windows, HID++ access over Bluetooth (especially BLE) has not
been tested with a real device yet.

**Monitors** can optionally be bound to every trigger. The monitor input source is switched
over DDC/CI; the buttons on the back of the monitors are no longer needed. See
[Monitors](#monitorler).

[↑ Contents](#icindekiler)

---

<a id="kurulum"></a>

## 2. Installation and maintenance

The latest version is on the download page: **<https://kemalover.github.io/kovmate-releases/>**. The setup package (`kovmate-setup-v27.01.1.zip`)
is for Windows and Linux and installs without internet; the small zips under `archive/` only update an installed kovmate. Extract the zip into a folder
(it does not run from inside the zip) and run the launcher at the top:
double-click **`Install-Windows.cmd`** on Windows; on Linux right-click **`Install-Linux.sh`** and
choose **Run as a Program**. The rest of the
installation happens on the installation page that opens in the browser. Package layout:

| Folder / file | Contents |
|---|---|
| `Install-Windows.cmd`, `Install-Linux.sh` | Launchers: open the installation page in the browser |
| `README.md`, `README.en.md` | User guide |
| `examples/` | Example config files (two computers, two monitors); the program does not use them, they are only examples |
| `scripts/` | Installer scripts (`install-windows.ps1`, `install-linux.sh`, `install_server.py`) and the program (`kovmate*.py`) |
| `data/` | Installation page (`install.html`), app interface (`setup_ui.html`), language file (`lang.tr_en.json`), udev/systemd files (`linux/`), GNOME extension (`gnome-extension/`), `VERSION` |

**Installing from the browser:** for security a browser cannot start programs on the computer, so
the installation is opened with a launcher. The launcher starts a small installer server that can
only be reached from this computer (127.0.0.1) and opens the installation page in the browser: language, channel (automatic or 1/2/3) and, on Linux, the sudo password; press
**Install** and a progress bar shows the current step and percentage, while the **Details**
window below it lists every step as it runs (it can be hidden or copied), with an **Open kovmate** button at the
end. If a version is already installed the page shows it; the new version is installed over it and
the config is kept. When the page is closed the server stops by itself within a few minutes.

<a id="kurulum-linux"></a>

### Linux

Supported: Ubuntu 20.04 and later (Python 3.8+, GNOME 3.36+). No extra Python packages needed.

**With the mouse:** extract the zip (in Files right-click → Extract Here), right-click
**`Install-Linux.sh`** and choose **Run as a Program**. The installer opens in the browser; no
`gio launch` or "Allow Launching" is needed. Recent GNOME Files opens a double-clicked script in the
text editor and does not run `.desktop` launchers outside the Desktop, which is why the right-click
menu is used. If the option is missing, the file lost its execute permission (e.g. the zip was
extracted with another tool): allow executing it in Properties, or open a terminal in the folder and
type `bash Install-Linux.sh`. The sudo password is taken from the page; it
is used only for this installation, kept in a temporary file only this user can read, and deleted
when the installation ends.

**In a terminal:**

```bash
unzip ~/Downloads/kovmate-setup-v27.01.1.zip -d ~/kovmate-install
cd ~/kovmate-install/kovmate
bash scripts/install-linux.sh --lang en          # install in the terminal
bash scripts/install-linux.sh --lang en --web    # or install in the browser
```

> **Important:** Run the script **without** `sudo`, as the user logged in to the desktop and
> from a terminal on the desktop. It asks for the sudo password itself where needed.
> If you run it from a terminal opened with `su` or SSH, the files are installed but the
> service cannot be started; see [Troubleshooting](#sorun-giderme).

The installation:

- Copies the program to `~/.local/share/kovmate/`: scripts under `scripts/`, data files under
  `data/`.
- Prepares the kovmate folder (`~/.config/kovmate/`; the config files under `config/`): converts a v1.x layout; if there is a config,
  selects this computer's one and checks that it matches the hardware (see [New computer](#yeni-bilgisayar)).
  The package ships no ready-made config.
- Installs the udev rule for access to the receiver (asks for the sudo password).
- Installs the GNOME helper extension.
- Installs the systemd user service, enables autostart and starts the service.
- Adds the `kovmate` command.

`--lang en` is remembered on this computer, so the option is only needed once. To give this computer's channel by hand on the
first installation: `--channel 2`.

**Wayland note:** On Wayland, applications cannot read the pointer position or register global
hotkeys. The small GNOME extension in the package (`kovmate@local`) does this. When the
extension is installed for the first time you need to **log out and back in** once; later updates
are loaded while you stay logged in. If a new login is needed, the installer and the kovmate app say
so and list what does not work until then; do it whenever it suits you. In an X11 session restarting GNOME with Alt+F2 → `r` → Enter is
also enough.

The installer chooses the right extension for the GNOME version: the new format for GNOME 45
and later, the old format for GNOME 3.36–44 (e.g. Ubuntu 20.04 / 22.04). If the extension
cannot be reached and the session is X11, the service reads the pointer directly from X11; in
that case edge switching works, but hotkeys and lock screen detection do not (a warning
appears in the log).

<a id="kurulum-windows"></a>

### Windows

**With the mouse:** extract the zip into a folder (right-click → **Extract All**) and double-click
**`Install-Windows.cmd`**. The installer opens in the browser; no PowerShell
window appears. If Windows says “Windows protected your PC”, click **More info → Run anyway**. The
installer server runs on PowerShell; Python does not need to be installed beforehand.

**In PowerShell**, in the extracted folder:

```powershell
powershell -ExecutionPolicy Bypass -File .\scripts\install-windows.ps1 -Lang en             # channel detected from the devices
powershell -ExecutionPolicy Bypass -File .\scripts\install-windows.ps1 -Lang en -Channel 3  # or by hand
powershell -ExecutionPolicy Bypass -File .\scripts\install-windows.ps1 -Lang en -Web        # install in the browser
```

The installation:

- If the computer has a compatible Python (64-bit, 3.11 - 3.15), kovmate uses it and installs nothing into it. Otherwise the Python in the kovmate-setup package goes only into the kovmate folder (`%LOCALAPPDATA%\kovmate\python`). If you later remove the Python that kovmate uses, run the installation again.
- The installation never connects to the internet, so it also completes on a computer in a closed network.
- Puts the files under `%LOCALAPPDATA%\kovmate\`: scripts in `scripts\`, data files in `data\`,
  the config in `config\`, settings files in `settings\`; only `kovmate.cmd` at the top (see [Config files](#config-dosyasi)).
- Starts the service in the background without a window (`pythonw`) and enables autostart.
- Adds a single Start menu shortcut: **"kovmate"** (the app; opens without a console /
  PowerShell window, with `pythonw`). Old shortcuts (restart, settings) are removed.
- Adds the `kovmate` command (by adding the folder to the user PATH). The command works
  in **newly opened** PowerShell or command prompt windows; no admin rights or script execution
  setting needed.
- Registers the application in **Settings → Apps** as "kovmate".

On first installation no config is created: the app opens with the **Set up my desk** screen (see [New
computer](#yeni-bilgisayar)). If the keyboard and mouse are connected to this computer at that
moment, the channel is detected from the devices (or choose the channel on the page / with
`-Channel N`); the screen opens with this channel. Logs:
`%LOCALAPPDATA%\kovmate\logs\` (see [Logs folder and full diagnostics](#tani)).

<a id="guncelleme"></a>

### Updating

On each computer, extract the new zip into an **empty folder** and run the installation again from
there (the launcher, or the commands above). If you extract the zip over the old
folder, files may not change. The existing config is **always kept**; settings introduced in a new
version that are missing from your config run with their default values.

The installation screen detects the version installed on the computer and offers options to match:

| State | Recommended | Other |
|---|---|---|
| Not installed | **Install** (config left from an earlier installation is used; the channel is not asked) | — |
| Package is newer | **Update (old → new)** | Uninstall |
| Same version | **Repair** (files, service and shortcuts are reinstalled; the config is not touched) | Uninstall |
| Incomplete/damaged installation | **Repair** | Uninstall |
| Package is older | **Uninstall** | Install older version (with a confirmation tick) |

When the version changes (update or going back to an older version) the config files and
`settings.json` are first copied to `config_backup/before_v<version>_<date>/`. Version order:
`2.0-rc9 < 2.0-rc10 < 2.0 < 2.0.1`. On the command line the installation stops if the package is
older than the installed version (exit code 3); to install it anyway add `--force` on Linux or
`-Force` on Windows.

**From v1.x to v2.0:** on the first run (including installation) the config folder is converted
automatically: `config.toml` → `config_<Name>.toml` (name from the computer name in `ortak.toml`),
`ortak.toml` → `common_config.toml`, the old history folder → `config_backup`, this computer's config
→ `settings.json`. Stamps in old files are read too.

Change the version number in the zip name (`v27.01.1`) to match the file you downloaded.

#### Updating from the app and automatically

**System → About → Update** updates kovmate without downloading and unpacking the package by hand. The ⚙ button next to it opens
the update settings. There are two places updates can come from:

- **Internet:** already selected, no address needed. Updates come from `https://kemalover.github.io/kovmate-releases/`.
- **Custom source:** for computers without internet access. Enter the address of your own server or of a shared folder on the
  network (see [Updating on a closed network](#closed-network) below).

This source is checked every time the app page opens (or is refreshed); if there is a new version, the Home page shows an
**Update** button.
Point at (or click) the version in the note to see what is new. Nothing is checked if Custom source is selected without an address.

You choose when it is installed:

- **Manual** (default): only when you press **Update**.
- **Automatic (once a day):** the running service checks once a day, even with the page closed, and installs a new version by
  itself. If the source can't be reached it tries again within an hour. In the **Advanced** view you can change **Check
  every**: a number and days, hours or minutes (for example 7 days, 2 hours, 30 minutes).

The source, the check interval and the **Manual / Automatic** choice are app settings of this computer and are saved right away. You can
take the source and the interval to another computer with **System → Settings → Transfer app settings** (the **Automatic** choice is not transferred).
The address of a network folder (`\\SERVER\share\kovmate` or `smb://server/share/kovmate`) works on both Windows and Linux.

When the installation finishes, the open page switches to the new version in the same tab. If you have unsaved changes it
waits until you save them.

**Switching to another version:** the **Specific version…** button lists the versions in the source; pick one and press
**Install**. It may be an older version; the config is kept and backed up first. If you pick anything but the latest,
automatic updates are switched to **Manual**, otherwise the latest version would be installed again at the next check. The
**Update** button always takes you to the latest version.

<a id="closed-network"></a>

**Updating on a closed network:** if the computers have no internet access, set up the source once on your own network:

1. On a computer with internet access open the [download page](https://kemalover.github.io/kovmate-releases/#offline) and choose **Prepare the offline update package**; it is prepared and downloaded right then.
2. Unpack the zip and copy its contents to a server or a shared folder on the network. For a new version do the same over the
   previous one, and copy `update.json` last, because versions are always read from this file.
3. On each computer select **Custom source** and enter the address of that place.

| Source | Example |
|---|---|
| HTTP server (IP or name) | `http://192.168.1.10:8000/kovmate/` |
| File server or a folder shared by a computer | Windows: `\\SERVER\share\kovmate` · Linux: `smb://server/share/kovmate` |
| A folder visible from this computer | `Z:\kovmate`, `/mnt/share/kovmate` |

What the folder contains:

| File | Contents |
|---|---|
| `update.json` | The latest version and the records of past versions |
| `archive/` | The update zip of the latest version |

To serve a folder over HTTP, `python3 -m http.server 8000` in that folder is enough.

- Files are compared with the SHA-256 hashes in `update.json`; a partly copied or damaged package is not installed.
- The config is kept and backed up. If the installation fails, or the service does not start with the new version, the old
  version is put back and that version is not retried automatically. Details: `logs/update.log`.
- A stopped service and the “Start at login” setting are not changed by an update.
- On Linux a version that also changes the device permissions needs the administrator password; it is not installed
  automatically and waits for the **Update** button in the app.
- If the share asks for a password, open it once in File Explorer (Linux: Files) and save the password.
- **Security:** kovmate runs the program it gets from this place. Only you should be able to write to it; on networks you
  don't trust use `https://` instead of `http://`, or a password-protected share.

The **installed version** is shown in the kovmate app: at the top left next to the logo and
on the **System** page. The installation page shows the version on the computer too. (On the command
line: `kovmate --version`.)

<a id="kaldirma"></a>

### Uninstalling

On both platforms:

```
kovmate uninstall            # asks for confirmation, keeps the config
kovmate uninstall --purge    # also deletes the config and the config history
kovmate uninstall -y         # does not ask
```

On Windows **Settings → Apps → kovmate → Uninstall** can also be used. The installation
screen (launcher) shows an **Uninstall…** button next to an installed program: it lists what is
removed, and “Also delete the settings and the config history” is the same as `--purge`. From the
package on the command line: `bash scripts/install-linux.sh --uninstall [--purge]` or
`powershell -ExecutionPolicy Bypass -File .\scripts\install-windows.ps1 -Uninstall [-Purge]`.

| | Linux | Windows |
|---|---|---|
| Service | Stopped and removed | Stopped |
| Quick Switch keys | Released | Released |
| Program files, commands | Deleted | Deleted |
| GNOME extension | Deleted | — |
| udev rule | Deleted (sudo) | — |
| Autostart, shortcuts, PATH, Apps entry | — | Deleted |
| Config files, `settings.json`, `config_backup`, activity log | Kept in place (`~/.config/kovmate`) | Kept in place (`%LOCALAPPDATA%\kovmate`; only the program files are deleted) |
| The Python in the package | — | Deleted (other Python installations on the computer are not touched) |

When you reinstall, the kept config is used automatically. Delete the folder by hand if you want;
`--purge` deletes the whole config folder (including the config history). On Windows: Start menu →
kovmate → Uninstall kovmate; on Linux the “Uninstall kovmate” entry in the app menu.

[↑ Contents](#icindekiler)

---

<a id="kullanim"></a>

## 3. Usage

Everything can be done from the **kovmate** app. The same can be done from the command
line: `kovmate <command>` (the commands are the same on both platforms).

<a id="ayar-uygulamasi"></a>
### The app (kovmate)

To open it:

- **Windows:** Start menu → **kovmate** (no PowerShell / console window)
- **Linux:** applications menu → **kovmate**
- or with the command: `kovmate setup`

The app opens in the browser (do not open `setup_ui.html` directly; it does not work on its own).
The page can only be opened from this computer (`127.0.0.1`, a new access key on every start); it
is not exposed to the network and needs no internet. No extra packages needed. The app closes by
itself when the page is closed.

The **menu** depends on the view. The **Simple** view has six items for everyday use: Home, Arrange my desk (Set up my desk on first setup), Flying clipboard (shown once a shared folder is set),
Service and Diagnostics, Settings, About. The **Advanced** view adds two groups: **My desk** and **Switch triggers**. The
**Switch to advanced view** / **Back to the Simple view** link below the menu changes the view. Group headings open and close
with ▸/▾; the « button below the menu hides it.

| Menu | Page | What you do there |
|---|---|---|
| | Home | **Getting started** (in the Simple view, step by step on first use: choose this computer, detect the monitors, add the first edge, save), warnings (service not running, config error, unsaved changes), **My desk now** with **Favorites** next to it (stacked in a narrow window) (a desk drawing: the layout is the one in this computer's display settings, a monitor not seen there stands at the side, mirrored monitors share one box; each monitor in the colour of the computer it shows, with its name and channel number; click a monitor to switch it to the other computer, with three or more computers you pick the target; the keyboard and mouse show, like links, the computer they are connected to and switch together when clicked if they are on this computer; separately only in the Advanced view), **Favorites** (one-click buttons: “Everything → X”, “Keyboard and mouse → X”, monitors, monitor presets; add from the list with **+ Add**, reorder and remove with **Edit**, **Default layout** brings back the original; the current state is marked ✓; in the Advanced view ▾ switches only the keyboard or only the mouse this time), at the bottom side by side a summary of the triggers on this computer and the service |
| | Arrange my desk | The basic settings of your desk; on first setup it is called **Set up my desk** and goes step by step, later it is shown in tabs or on a single page: a drawing of your desk (computers, monitors and the cables between them), how to switch (edge/corner, Quick Switch keys, mouse follow); see [New computer](#yeni-bilgisayar) |
| My desk (Advanced) | Behavior, Files and Transfer | The settings pages below |
| Switch triggers (Advanced) | Edges and corners, Keyboard and Mouse | The settings pages below |
| System | Service and Diagnostics › Service | Status; start, stop, restart; enable/disable autostart; the **Live log** button opens Logs → Service log |
| System | Service and Diagnostics › Diagnostics | Groups: **Report and hardware**, **Keyboard and mouse tests**, in the Advanced view **Developer tools**. **Full diagnostics** (checks everything and writes the report to the logs folder) and **Download diagnostics package (zip)** / **Download as a single file (.md)** / **Copy to clipboard (.md)**, **Short diagnostics** if a file can't be sent, see [Logs folder and full diagnostics](#tani); this computer's hardware; Quick Switch test and keyboard follow test (optionally the service is stopped during the test and started again). In the Advanced view also: config check, list devices and monitors, switch a monitor's input, monitor diagnostics (Linux), live pointer position, release keys, **Terminal** (type kovmate commands one after another, ↑/↓ previous commands, Ctrl+C / Stop; the command-line equivalents are below it) |
| System | Settings | **Appearance** (language, light/dark/system, view Simple/Advanced, colour theme, window and panel sizes: widths and heights changed by dragging are kept for the next start; “Reset to default sizes”), **Shared folder** (see [Flying clipboard](#ucan-pano)), **Transfer app settings** (language, update source and interval, theme, view, page layouts, window sizes and Favorites move to another computer in a file; the config of your desk is on **Files and Transfer**) |
| System | Service and Diagnostics › Logs | **Service log** (last N lines, live; **Clear** only empties the window, on Windows **Delete** deletes the history; on Linux journald keeps the log) and **Activity log** (every action done in the app: commands, saving, import, download, editing by hand, history actions; click a line for details) tabs; **Logging** is on the right. Drag the line in the header of the action table to resize its columns. Both refresh on their own while open; **Refresh** reloads at once; in the **Options ▾** menu **↓ Newest first / ↑ Newest last** changes the order and is remembered. The activity log shows the last 10 actions, or all of them when enlarged; **Options ▾ → Lines** sets the number (10, 50, 100, 300, All). To report a problem, choose a few lines and press **Copy** |
| System | About | Version, operating system (with version and build number), the Python version kovmate uses, **Update** (looks for a new version and installs it), the ⚙ next to it opens the update settings (source, manual / automatic; see [Updating](#guncelleme)), the release page and GitHub address, how to uninstall; in the Advanced view also an **Installation details** button (opens beside it: folders and files as a tree; clicking a file name opens the file manager) |

**View** (System → Settings, or the link below the menu): **Simple / Advanced**. It only changes how much is
shown; the settings and files are the same. In the Simple view the descriptions are behind the ⓘ mark
next to the heading (shown on hover). If a page has settings that are not shown, a line
“N more items in the Advanced view” appears at the bottom of the page; the ones that differ from the
default are counted, and **Show** opens them on that page only. Command-line equivalents
(`kovmate …`), file paths, hardware settings, monitor presets and **✎ Edit by hand** are only in the Advanced view.
The view is per computer (`settings.json` → `ui_level`); an installation without a record opens in
Advanced, one newly created with **Set up my desk** in Simple.

Commands run with buttons; the output streams live in a console on the page. Commands that do not
end by themselves (live log, pointer position) are interrupted with **Stop**.

Monitor and device commands use the **saved** config; if there are unsaved settings changes, a
warning appears on the page. One command runs at a time. Lines in the output consoles are colored by
level (info normal, warning yellow, error red, debug dim). Every log window has the same top row: on
the left the title, **● Live** (with the last refresh time next to it) and **Options ▾**; on the right, depending on the
window, **Copy** (in the logs only the lines shown), **Copy all** (all entries, ignoring the filter and the number of lines), **Refresh**, **Clear** (only empties the window; the log is not deleted) and **Delete** (deletes the
history of the log, asks first). The Options menu holds the filter (a text box and the **Info / Warning / Error / Debug**
buttons, which also explain the colors; All / Successful / Failed in the activity log), the number of lines and the order;
it stays open while you choose. While a filter is on, the button is colored and shows it; **Clear filter** brings
everything back. System → Service and Diagnostics → Logs → Logging also applies to the
activity log: “Do not keep a log” records no actions, “Last N days” deletes older ones; the activity log keeps at most about the last 1000 actions. The terminal only runs kovmate commands (it is not a shell).

System → Settings selects the **language** (TR / EN),
the **theme** (Light / Dark / System), the **colour theme** and the
**view** (Simple / Advanced). These are for this computer only (`settings.json`), are saved right away and do not change the
config files.

**Page layout:** on pages with sections (all except Home) the sliding icon switch at the top right shows the sections in tabs (left icon) or one below the other on a single page (right icon); click or drag it; the choice applies to every page and is remembered on this computer.

Settings pages:

| Page | What you do there |
|---|---|
| Arrange my desk | A drawing of your desk: monitors, computers, the keyboard and the cables between them. Monitor places come from the computer's display settings (**Open display settings**) and change here when they change there; a monitor not visible right now stays dashed where it was last seen, one never seen is on the right. To connect, pull a cable from a **+** mark: from a monitor to a computer or the other way round; you are asked which input it is plugged into. Click a cable to change its input or remove the connection. Click a monitor or a computer to open its name and options on the side. Drag from the 1/2/3 key on the keyboard to a computer and that key selects it (it swaps with the computer on that channel; inputs, triggers and layouts go with the computer; Ctrl+Z undoes). In the Advanced view, a **Monitor presets** tab: named presets such as “left Ubuntu, right Windows”; click a monitor to choose a computer; bound to a hotkey, an edge/corner or a Quick Switch key, a preset spreads the monitors across computers in one move. If a preset switches all monitors to one computer, the keyboard and mouse move there too (can be turned off with the box on the card). **Scan again** finds the monitors connected to this computer with their serial numbers. In the Advanced view, **import** a computer from its panel: `config_<Name>.toml`; you can also **drag and drop** the file onto the computer in the drawing. If the file belongs to another channel, you are asked. In the computer panel, **Type**: Desktop or Laptop (see [Laptop](#dizustu)). |
| Edges and corners | Each computer's screen layout and zones. Click the + mark at a corner, edge or the center of a screen to add a zone; for each zone choose the target computer, the devices to switch, the monitors and the dwell time. Zones where two monitors meet are flagged with a warning. |
| Keyboard and Mouse | Three sections: **Quick Switch keys** (for each of the 1/2/3 keys, what switches when it is pressed on another computer and when it is pressed again on that computer; below, who manages the keys and keyboard follow), **Hotkeys** (tips right below the description; a key combination is recorded by pressing it; choose a target computer or a monitor preset) and **Mouse** (monitor and keyboard follow when the mouse switches with its channel button `follow_mouse`, switching with the thumb button `mouse_switch_button`; see [Switching with the mouse](#fare-gecis)). |
| Behavior | Three groups: **Switching behavior** (whether the keyboard/mouse follow the monitors, the monitor to switch on a manual switch, automatic switches only to computers where kovmate was seen), **Timing** (Advanced: dwell and cooldown times, lock screen, default devices in zones), **Hardware** (Advanced: read the monitor input first, pointer polling interval and source, receiver/keyboard/mouse selection). A ● appears next to a value that differs from the default; clicking it resets it. |
| Files and Transfer | The config of your desk is transferred only on this page. In the Simple view **Config files** (saving) on the left, **Import/export** on the right; clicking one of the files to be written opens its content right below it, clicking again or ✕ closes it. In the Advanced view, on the left, file tabs: `common_config.toml` and each computer's `config_<Name>.toml`; preview, revision, check and **✎ Edit by hand** (the file is written as is, with its comments; it is checked first). Status marks: green ✓ same as saved, yellow ● changed, gray ? unknown (that computer's config has not been read yet; its file is not written), red ✗ error, – not used. On the right, **Import/export** (import files, export the layout, **Download all config files (zip)**: `common_config.toml` and all `config_<Name>.toml` in one zip; on the other computer choose the zip with Import and all configs in it are imported together, then Save); the **Download the other computers' files one by one** row gives the files separately. Save is below the files. |

How it works:

- The settings are in the config folder (see [Config files](#config-dosyasi)): **`common_config.toml`**
  is the same on all computers; each computer has its own **`config_<Name>.toml`**.
- The app keeps **the whole setup** in one place: click a computer to edit its settings. “Save”
  writes the changed files (the shared file and those of all known computers) into this folder.
- To distribute, copy the `common_config.toml` and `config_*.toml` files in the folder to the other
  computers' config folders; there, Service → Restart. The folder is read on start: files that came
  from another computer or were edited by hand are taken into the app automatically.
- You can also fine-tune on a computer itself (by opening the app there). If you then distribute
  centrally, first copy that computer's current `config_<Name>.toml` into this folder (or drag it onto
  the computer); otherwise the service on that computer notices that its fine-tuning was lost and
  warns (see [Config history](#gecmis)).
- A computer whose config was never read gets no `config_<Name>.toml` written or downloaded: its
  zones are unknown, so it would replace the real file and delete them.
- The first line of the files holds a **stamp**: revision, date, which computer wrote it. The
  revision only increases when the content changes; an unchanged file is written byte for byte
  the same.
- The **Save** button and the “Unsaved changes” warning only appear when the settings in a
  config file would actually change. Changing something and setting it back, or undoing it,
  leaves nothing to save. A file that differs only in comment lines (e.g. one generated by an
  older version) does not count as changed and is left as it is when saving.
- Before saving, the files go through the service's own check (`check`); if it fails, no file
  changes and the error is shown. Overwritten versions are kept in the local history.
- The files are written from scratch with comments. **Comments added by hand are not kept**
  (the previous version stays in the history).
- Moving from the single-file layout (v1.8 and earlier): the app reads the existing
  `config_<Name>.toml`; on the first “Save” the settings are split into `common_config.toml` + `config_<Name>.toml`.
  The service keeps working with the single-file layout too.
- The app stores the setup in `setup.json` (including the imported settings of other computers).
  If this computer's files were changed by hand, they are read again on start.
- For screen coordinates “Get the screen layout from this computer” gives the most accurate
  result; the other computers' screens come from the imported config or are set by hand.
- In “Duplicate” mode Windows reports two monitors as one screen. If the screen layout is taken
  in this mode, zones on a screen that no longer exists are kept as free areas with their old
  coordinates and a warning is shown; they are not moved to another screen.
- **Language:** System → Settings → **TR / EN**. The
  choice is for this computer only; no need to press Save; the interface changes
  immediately, service messages after the service restarts.
- **Undo / Redo:** the buttons in the top bar or Ctrl+Z / Ctrl+Y (Ctrl+Shift+Z). Undo also works
  after saving; the revision stamps of the files are not undone.
- For a computer without defined screens, “Create from monitors” on “Edges and corners” creates
  an estimated screen layout from the desk arrangement of the monitors connected to it.
- The app closes by itself when the page is closed (or with “Close” at the top right).

<a id="ucan-pano"></a>

### Flying clipboard

Even if the two computers are not on the same network, text you copy is carried to the other computer through a
folder both can reach (a network share or a synced folder). First, on each computer, enter the
folder's path on that computer in **System → Settings → Shared folder** (`\\server\share\folder`, `smb://server/share/folder` or `/mnt/share/folder`) or pick it with **Browse…**, and press
**Test the folder**. The path is saved right away and is not carried to other computers. Clearing **Use the shared folder on this
computer** keeps the path. Once at least two computers see the folder, **Flying clipboard** appears in
the left menu; turn each computer on in its **Settings** tab.

- **With a shortcut (default):** select text and press **Ctrl+Alt+C** to copy and send it; paste it on the other
  computer with **Ctrl+Alt+V**. Ctrl+C / Ctrl+V stay with each computer's own clipboard; pasting does not change the
  local clipboard. Backup shortcuts Ctrl+Alt+Shift+C / V; all four can be changed or left empty.
- **Every copy automatically:** every Ctrl+C is written to the folder; when you switch to the other computer (keyboard
  or mouse arrives) it is taken into the clipboard if it was copied within 30 minutes and there is no newer copy there.
- **History:** the last 20 entries across all computers (who copied, who took or pasted it and when); when full the
  oldest is deleted. The list refreshes by itself while open. Entries can be copied again or removed one by one with **Delete**. **Clear history** deletes this computer's entries at once and the
  others' while kovmate runs there.
- Only text is carried, up to 20,000 characters. Copies marked by a password manager are not sent.
- **Encryption** (Advanced view, off by default): turn it on if others can reach the folder and enter the same password
  on every computer. The password never leaves the computer and is not written to settings files or diagnostics.

Where the shortcuts do not work: windows running as administrator (Windows), remote desktop / Citrix windows, a few
programs that ignore Ctrl+Insert / Shift+Insert. If the selection cannot be copied, only text copied with Ctrl+C in the
last 30 seconds is sent. On Windows AltGr = Ctrl+Alt, so if AltGr+C / AltGr+V types a character in your keyboard layout
the app warns you; you can change the shortcut. On GNOME, if the extension is not loaded yet, the Flying clipboard page asks you to log out and back in once; on other Linux
desktops only the automatic option works (needs `wl-clipboard` or `xclip`). Security software on company computers
may block sending virtual keys.

<a id="ortak-profil"></a>

### Carrying the config through a shared folder

If the computers have a shared folder set, the config can be carried over without copying files: **Files and Transfer → Import/export → With shared folder**.

- **Send to the shared folder** puts the saved config in the folder. With **Also save to the shared folder** they go by themselves after Save.
- **Exporting by hand** (config backup, layout, zip) writes the file to the `kovmate-export` subfolder of the shared folder; you can also download it to
  this computer. If the folder cannot be reached, the file is downloaded.
- **Logs:** on System → Service and Diagnostics → Logs, **Export** copies the log as it is at that moment to the same subfolder (the file name contains the
  computer's name). The diagnostics files (zip, .md) go there too. Anyone who can see the folder can read these files.
- If no shared folder is set, you are asked where to save the file; if the browser cannot ask, it goes to the download folder. Hover over an export button
  to see where the file will go.
- When kovmate is opened on the other computer it shows **New config available**. **See the differences and take** lists what will change; nothing
  changes until you press **Take**. The previous config stays in the config history.
- If the config was changed on both computers, you choose which one stays.
- App settings (language, updates, the path of the shared folder) are not carried over. Each computer's own file (zones, fine tuning) is in the folder as a backup.
- **If you prepared the other computer's file here** (e.g. for Linux on Windows), it is sent too when the folder does not have one; a file that computer sent
  itself is not overwritten. There you see **A config has been prepared for this computer**: look at the differences and take it, or choose **Keep the one
  here**. The **Files** list shows which files will be sent.
- **If the other computer changed and sent its own file**, you see **There is a newer configuration for …** here (also on the Home page). Taking it only refreshes
  the copy here; how this computer works does not change. In the file list, ↓ marks a newer version you can take.
- **On a newly installed computer**, **Take from the shared folder** on the Set up my desk screen brings in the config from the folder.

<a id="servis"></a>

### Managing the service

| Command | What it does |
|---|---|
| `kovmate status` | Is the service running, does it start at login, version, last log lines |
| `kovmate restart` | Checks the config, restarts the service, shows the new log lines |
| `kovmate stop` | Stops the service (the Quick Switch keys are released) |
| `kovmate start` | Starts the service (checks the config first) |
| `kovmate pause [minutes]` | Pauses the service: it keeps running but makes no switches; the Quick Switch keys are left to the keyboard. Without minutes, until “Resume”. See [Safety and pausing](#guvenlik) |
| `kovmate resume` | Removes the pause |
| `kovmate cookies` | Only reads the keyboard and mouse channel marks (CHANGE_HOST cookies) and this computer's record |
| `kovmate disable` | Stops the service and disables autostart; the program stays installed |
| `kovmate enable` | Enables autostart and starts the service |
| `kovmate log` | Last lines of the log (`-n 100` number of lines, `-f` follow live) |
| `kovmate check` | Validates the config; lists which zones and hotkeys will be used |
| `kovmate setup` | Opens the app in the browser; see [The app](#ayar-uygulamasi) |
| `kovmate history` | Config history; see [Config history](#gecmis) |
| `kovmate restore <no>` | Restores a config from the history |
| `kovmate update [--check] [-y]` | Looks for a new version and asks before installing; `--check`: only look, `-y`: don't ask. `--list`: versions in the source, `--to <version>`: installs a specific version. `--source <address or folder>` sets the source, `--mode manual\|auto` sets manual / automatic; see [Updating](#guncelleme) |
| `kovmate diagnose [--zip] [--md]` | Full diagnostics: version, system, config, activation, hardware, screens, service, recent log and activity log in one report, written as `logs/diagnose-<date>.txt`. `--zip`: logs folder + config in one zip (to Downloads); `--md`: the same as one Markdown file (in `logs/`, if a zip can't be sent); see [Logs folder and full diagnostics](#tani) |
| `kovmate diagnose --brief [min]` | Short diagnostics: findings, status and the log of the last minutes (default 30) on screen; names are hidden, no file is written |
| `kovmate hardware` | Receiver, Bluetooth devices, keyboard, mouse (with role), monitors (built-in display, DDC/CI) and computer type on this computer |
| `kovmate activate [--force]` | Checks that the config matches this computer's hardware and activates it (`--force`: even if it does not); see [New computer](#yeni-bilgisayar) |
| `kovmate uninstall` | Uninstalls; see [Uninstalling](#kaldirma) |
| `kovmate` | Without an option it behaves like `status` |
| `kovmate --help` | All commands |

**After changing settings** run `kovmate restart`. If the config is invalid, the error
is shown with its line and the service is left alone; it keeps running with the old settings.
In the app: Service → Restart.

To **disable temporarily**, `kovmate disable` is enough, and `kovmate enable` to
turn it back on; no need to uninstall and reinstall. To stop only for this session, use
`stop` / `start`.

Only one service can run at a time. A second copy exits saying "the service is already running".

<a id="cihaz-komutlari"></a>

### Keyboard/mouse commands

| Command | What it does |
|---|---|
| `kovmate --version` | Installed version |
| `kovmate list` | Receiver, paired devices and this computer's channel |
| `kovmate where` | Monitors, zones, hotkeys and the live pointer position |
| `kovmate switch 1` | Manual switch (`--only mouse` / `--only keyboard`; if that computer has no monitor its primary monitor moves too, `--display NAME\|none`) |
| `kovmate check-quick-switch` | Can the keyboard's Quick Switch keys be captured? (live test) |
| `kovmate check-follow` | Does the mouse support the redirect used by keyboard follow? |
| `kovmate release-keys` | Releases Quick Switch keys that stayed captured |
| `kovmate -v run` | Runs the service in the foreground with a verbose log (`stop` first) |

Before the `check-*` tests stop the service (`kovmate stop`) or set `quick_switch_mode`
to `"native"`; otherwise the service and the test react at the same time.

<a id="monitor-komutlari"></a>

### Monitor commands

| Command | What it does |
|---|---|
| `kovmate display list` | Monitors, serial numbers, current and supported inputs |
| `kovmate display set <monitor> <input>` | Switch an input by hand, e.g. `display set SERIAL-RIGHT hdmi1` (not sent if already on that input; `-f` always sends) |
| `kovmate display switch <channel> [display ...]` | Switches the displays in the config to the channel (all if none given) |
| `kovmate display layout <name>` | Applies the layout from the config |
| `kovmate display diag` | Linux: diagnostics if no monitor is found |

Instead of the monitor name you can give the serial number, model, connector name or the index
from `display list`. `display switch` and `display layout` use the `[[display]]` / `[[layout]]`
definitions in the config.

[↑ Contents](#icindekiler)

---

<a id="yapilandirma"></a>

## 4. Configuration

**The config and the app settings are separate:** the _config_ is your desk (computers, monitors, how to switch;
`common_config.toml` and `config_<Name>.toml`), the _app settings_ are kovmate's preferences on this computer (language,
updates, the path of the shared folder, theme, view, page layouts; `settings.json`). They are backed up and moved separately.

After editing a file by hand, validate with `kovmate check` and run `kovmate restart`.

<a id="config-dosyasi"></a>

### Config files

**Example files:** the `examples/en/` folder in the package holds `common_config.toml`, `config_Windows.toml` and
`config_Ubuntu.toml` for a desk with two computers (channel 1 Windows, channel 2 Ubuntu) and two monitors (Turkish
ones in `examples/`). The program does not read this folder; the files only show how a config is written. The
serial numbers (`SERIAL-LEFT`, `SERIAL-RIGHT`) are placeholders. Creating your own config with the app's
**Set up my desk** screen is recommended.

kovmate folder: on Linux `~/.config/kovmate/`, on Windows `%LOCALAPPDATA%\kovmate\` (on Windows
the program files are here too). The files are in subfolders by kind:

```
kovmate/
  config/          common_config.toml, config_<Name>.toml   (the config folder)
  settings/        settings.json, setup.json  (Windows: python-path.txt, service.pid)
  config_backup/   config history
  logs/            service.log, activity_log.jsonl, install-*.log, diagnose-*.txt
  scripts/         kovmate.py … (Windows only; on Linux ~/.local/share/kovmate/scripts)
  data/            setup_ui.html, lang.tr_en.json, VERSION (on Linux ~/.local/share/kovmate/data)
  kovmate.cmd      the kovmate command (Windows only)
```

The old single-folder layout is moved automatically on update and on first
start; if a file with the same name exists in both places, the one at the top goes to
`config_backup/before_layout_<date>/`. If `--config` names a folder that is not called `config`
(e.g. a folder copied by hand), everything is looked up in that folder as before.

| File | Content | Between computers |
|---|---|---|
| `common_config.toml` | Computers and their channels, channels in use, monitors (serial number, port → computer), monitor placements, Quick Switch keys and mode, keyboard follow (on/off), hotkeys | Must be **the same everywhere** |
| `config_<Name>.toml` | A computer's channel, zones, screen layout, dwell times, lock screen, pointer source, receiver/device selection, keyboard follow target, hotkeys valid only on that computer. One file per computer (e.g. `config_Ubuntu.toml`, `config_Windows.toml`); **all of them can live in every folder** | Computer-specific |
| `settings/settings.json` | Which `config_<Name>.toml` this computer uses, and the app settings (language, update source, path of the shared folder, theme …). Kept per computer name (hostname); even if the folder is copied to another computer, each computer finds its own entry | Local |
| `config_backup/` | Config history; see [Config history](#gecmis) | Local |
| `logs/` | All logs: `service.log`, `activity_log.jsonl` (actions done from the app; System → Service and Diagnostics → Logs → Activity log), `install-*.log`, `diagnose-*.txt`; see [Logs folder and full diagnostics](#tani) | Local |
| `settings/setup.json` | The app's drawing and layout information | Local |

Distributing is easy: save in the app on one computer, copy the `common_config.toml` and
`config_*.toml` files in the folder to the other computer's config folder, then there Service →
Restart. If a computer is renamed, its file is renamed too (`config_<New name>.toml`; the old version
stays in the history); the other computers find their own config again by channel number.
Turkish letters in file names are simplified (Masaüstü → `config_Masaustu.toml`).

Rules:

- If there is no `common_config.toml`, everything is read from `config_<Name>.toml` (single-file layout; v1.8
  and earlier).
- Behavior and flying clipboard options can differ per computer: what is written in
  `config_<Name>.toml` replaces the shared value on that computer (list: [General settings](#genel-ayarlar)).
- If any other shared setting (channels, monitors, Quick Switch keys, keyboard follow) is also written in `config_<Name>.toml`, the one in `common_config.toml` applies; `check`
  says which line was ignored. A computer-specific setting written in `common_config.toml` is ignored.
- Hotkeys in `config_<Name>.toml` are added to the shared hotkeys; if the same keys are also in
  `common_config.toml`, the shared one applies.
- `[[computer]]`, `[[screen]]`, `desk`, `model` are drawing information for the app; the service
  does not use them. Exception: `form_factor = "laptop"` in `[[computer]]` enables the `check` warnings below.

<a id="dizustu"></a>

**Laptop:** Choosing Type = Laptop in the computer panel writes `form_factor = "laptop"` into the
`[[computer]]` entry in `common_config.toml`. The service reads the screen layout every 2 seconds;
when an external monitor is plugged in or out the zones are recalculated, and `leftmost` /
`rightmost` / `primary` / `desktop` zones move to the laptop's own screen. A zone that cannot be built
in that layout (e.g. `monitor = 1` but only one screen is left) no longer stops the service; it is
skipped with a warning in the log. For a laptop these also give warnings (app preview and
`kovmate check`):
- `bluetooth = false`: the keyboard and mouse cannot be found while the receiver is not plugged in.
- The screen layout has no built-in screen: the laptop's own screen is the screen with no monitor selected.
- A zone defined by monitor number (`monitor = 1`): it points to another screen when the count changes.
- A fixed-coordinate zone that is off screen when only the laptop's own screen is left.

The built-in screen has no DDC/CI input switching; while the external monitor is unplugged, triggers
with monitors log "not found" and the keyboard and mouse still switch. Each channel
holds one pairing, so pairing the laptop's channel over Bluetooth keeps it working when you forget the
receiver.
- On the command line `--config` can be a folder, a `config_<Name>.toml` or (v1.x) a `config.toml`
  path; without it the config folder and `settings.json` are used.

<a id="yeni-bilgisayar"></a>

**New computer and activation:** The package ships no ready-made config (earlier the package
contained a config with the author's own monitors and computer names; installed on another computer,
the app behaved as if that setup existed). Without a config the app opens with the **Set up my desk** screen:

- **Create a new config:** the app scans this computer (operating system, USB receiver or
  Bluetooth device, monitor serial numbers and current inputs, screen layout). You pick the
  Quick Switch key of this computer, the keys of the other computers (one or several) and
  this computer's name; the monitors (their current input as this computer's input) and the screen
  layout are prepared. Pick the other computers' inputs and save.
- **Import config:** on the other computer **Files and Transfer → Back up config**
  gives a single `kovmate-config-<date>.json` file (`common_config.toml` and all
  `config_<Name>.toml`); the config zip downloaded from Config can be chosen too. The screen shows whether each computer in the file matches this computer's
  hardware and suggests the matching one.

**Setup steps and Arrange my desk:** after creating a new config the setup continues in three
steps: 1. My desk (add / delete computers, at most 3; rescan monitors or add one by hand; pull a cable from a +
mark to choose each computer's input), 2. How to switch? (screen edge, what the
Quick Switch keys move, mouse following), 3. Try and save. After an import it goes straight to **Try and save**.
The same settings can later be edited on the **Arrange my desk** page (right below Home in the menu), in tabs or on a single page.

**Activation:** when a config is first used on this computer (installation, service start, saving
or importing in the app) the hardware is checked once; the result is kept in `settings.json` under
this computer's entry (`activation`). Only a definite mismatch blocks:

- the config is for a computer with another operating system;
- the monitors can be read but none of the monitors (serial numbers) in the config is there;
- there is neither a USB receiver nor a compatible keyboard or mouse connected over Bluetooth;
- the config asks for a specific receiver type (`receiver = "bolt"` or `"unifying"`) and this computer has another.

If the monitors cannot be read (e.g. they show the other computer at that moment) or some are
missing, there is only a warning. With a blocked config the service does not switch (`kovmate start`
does not start it, at login the service exits without switching); the app shows the reason on every
page: **Set up my desk again**, **Check again** (after plugging in the receiver) or **Activate anyway**. On the
command line: `kovmate activate` (check again), `kovmate activate --force` (activate anyway); the state
is shown by `kovmate status`. A config given with `--config file.toml` in a folder without
`settings.json` is not checked.

Sections:

| Section | File | Purpose | Details |
|---|---|---|---|
| `[general]` | both | Channel, timing (local); channels, Quick Switch mode, `display_force` (shared) | [General settings](#genel-ayarlar) |
| `[devices]` | config | Selection by name if several keyboards/mice are paired | [Troubleshooting](#sorun-giderme) |
| `[[zone]]` | config | Switching with a screen edge / corner / area | [Zones](#bolgeler) |
| `[[hotkey]]` | shared (local additions) | Switching with a hotkey | [Hotkeys](#kisayollar) |
| `[quick_switch.N]` | shared | Monitors to switch on Quick Switch key N | [Quick Switch keys](#switch-keys), [Monitors](#monitorler) |
| `[[display]]` | shared | Monitor definition: serial number, channel → input, `force` | [Monitors](#monitorler) |
| `[[layout]]` | shared | Named monitor placement | [Monitors](#monitorler) |

<a id="gecmis"></a>
### Config history and warnings

Each computer keeps the previous versions of the `common_config.toml` and `config_<Name>.toml` files it
used in the **`config_backup/`** folder inside the config folder (the last 30 versions per file). In
the app, the **Files and Transfer → Config history** tab shows every entry; each row has Show / Restore / Delete, with
**Delete all** at the top. **Show** opens the entry side by side with the file's current version: the
entry on the left, the current file on the right; lines only in the entry are red, lines only in the
current file are green, changed lines have a yellow bar (“Differences only” hides identical lines). Uninstalling leaves the folder in place; delete it by hand if you want.

When starting, the service compares the loaded files with the history. In a suspicious case it
shows a **desktop notification** (a warning window on Windows) and writes to the log; it also
appears in the output of `check` and `restart` and at the top of the settings app:

| Situation | Level |
|---|---|
| The incoming file is **older** than the one used on this computer before (lower revision) | Warning |
| The same revision arrived with different content: the file may have been changed separately on two computers | Warning |
| `config_<Name>.toml` was prepared on another computer and is **not based** on this computer's latest version; computer-specific settings differ (fine-tuning done here may have been lost). The differences are listed. | Warning |
| Prepared on another computer, based on this computer's latest version | Info |
| The file was edited by hand (the stamp does not match) | Info |

A warning is shown once; the new file is added to the history. The service never rolls back a
file by itself and never refuses to run. To roll back:

```
kovmate history              # entries: no, file, revision, writer, date, warnings
kovmate history show 12      # content of entry 12
kovmate restore 12           # restore (the current version is added to the history too), then: restart
```

<a id="genel-ayarlar"></a>

### General settings (`[general]`)

`channels`, `display_force`, `quick_switch_mode`, `quick_switch_devices`, `quick_switch_cids`,
`follow_keyboard`, `follow_mouse`, `mouse_switch_button` and `safe_targets` are in **`common_config.toml`** (all
computers); the others are in `config_<Name>.toml`. In the single-file layout they are all in `config_<Name>.toml`.

**A value for one computer:** `display_force`, `follow_mouse`, `mouse_switch_button`, `safe_targets`
and `devices_follow_displays` can also be written in a computer's `config_<Name>.toml`; what is written
there applies on that computer only. In the app, click the computer's column on the Behavior page; ↺ goes back to the shared value.

| Setting | Default | Description |
|---|---|---|
| `this_channel` | — | This computer's channel. If it does not match what the devices report, a warning appears in the log. |
| `channels` | `[1, 2, 3]` | Channels in use. Zones, hotkeys, Quick Switch keys and keyboard follow going to a disabled channel are disabled. |
| `dwell_ms` | 250 | Switching happens when the pointer stays in a zone this long. |
| `cooldown_ms` | 1500 | Minimum time between two switches. |
| `switch_when_locked` | `true` | Linux: edge and hotkey switching on the lock screen. `false` = off. |
| `backend` | `auto` | Pointer source: `gnome`, `x11`, `hyprland`, `windows`. |
| `display_force` | `false` | Monitor input: `false` = read first, no command if already right; `true` = always sent. See [Monitors](#monitorler). |
| `quick_switch_mode` | `control` | See [Quick Switch keys](#switch-keys). |
| `follow_keyboard` | `false` | See [Quick Switch keys](#switch-keys). |
| `follow_mouse` | `true` | When the mouse switches with its own channel button, the monitor and keyboard follow. See [Switching with the mouse](#fare-gecis). |
| `mouse_switch_button` | `"none"` | `"gesture"` = the mouse's thumb (gesture) button switches to the next computer; a control code also works (e.g. `"0x00C3"`). See [Switching with the mouse](#fare-gecis). |
| `safe_targets` | `true` | Automatic switches (edges and corners, “no monitor left”, mouse follow) never take the keyboard and mouse to a computer where kovmate was never seen. See [Safety and pausing](#guvenlik). |

<a id="update"></a>

**Language, updates and the shared folder** are not in the config but in each computer's app settings (`settings.json`). Values found in
older configs (`language`, `[update]`, `shared_folder`) are moved there on first start and leave the file at the next save. Update all
computers to the same version; an older version looks for these values in the config.

**Removing / adding back a computer:** In the config of every remaining computer change the
`channels` list, e.g. `channels = [1, 2]` when removing channel 3. Then run
`kovmate restart`. You do not need to delete the zones and hotkeys for channel 3; the
service skips them. When the computer comes back, add it to the list again.

<a id="dil"></a>

**Language:** Turkish is the default. For English choose **System → Settings → English** in the app, then `kovmate restart`.
The choice is for that computer only. The commands, the log, notifications, the settings
app and the config comments generated by the settings app use it. The installers use the
chosen language; on first installation `--lang en` (Linux) / `-Lang en`
(Windows) can be given, which is remembered. To see a single command in another
language: `KOVMATE_LANG=en kovmate check` (the environment variable overrides the
chosen language). The comments in the config files are Turkish by default; they are rewritten in the chosen
language when you save in the settings app. Names you give (zones, monitors, layouts) are not
translated.

**Lock screen:**

- **Linux:** Follows the setting.
- **Windows:** On the lock screen the pointer position and hotkeys are hidden from applications,
  so edge and hotkey switching do not work. The Quick Switch key on the keyboard works.
- **UAC prompts:** Zones are paused while one is open.

<a id="bolgeler"></a>

### Zones (`[[zone]]`)

Each `[[zone]]` in the config is a trigger zone:

```toml
[[zone]]
name = "Right edge middle"
type = "edge"            # edge | corner | area | rect
edge = "right"           # left | right | top | bottom
span = [0.25, 0.75]      # only 25%–75% of the edge
thickness = 2            # pixels
monitor = "desktop"      # desktop | monitor name ([[display]] name) | rightmost | leftmost | topmost | bottommost | primary | 0 | 1 ...
target_channel = 1
dwell_ms = 300           # optional, zone-specific dwell time
devices = ["keyboard", "mouse"]   # optional: can also be just ["mouse"]
no_screen = "display"    # no monitor chosen and no screen at the target: "display" switches that
                         # computer's primary monitor too, "devices" only the keyboard and mouse (if not written it
                         # works like "display" and the Config preview says the question is unanswered)

[[zone]]
name = "Top right corner"
type = "corner"
corner = "top-right"
monitor = "left"         # stays on this monitor
size = 8
target_channel = 1

[[zone]]
name = "Take the right monitor to this computer"
type = "area"            # the whole monitor
monitor = "right"
target_channel = 2       # this computer's own channel: only the monitor switches
displays = ["right"]

[[zone]]
name = "Custom area"
type = "rect"
x = 0
y = 1000
w = 3
h = 80
target_channel = 1
```

- To find coordinates, run the `where` command and move the pointer where you want.
- `monitor = "desktop"` is the outer edge of the desktop, computed from the monitors that **show this computer** at that
  moment. An edge is every monitor edge with no other monitor next to it (`span` applies to each monitor): with left, middle and
  right monitors and one below the middle, the bottom edge is that of the left, right and lower monitors, not the middle one. If
  the pointer goes over the edge onto a monitor that does not show this computer and stays there, that counts too, unless an
  `area` zone takes that monitor here. When one of them switches to another computer, the edge or corner moves to the remaining monitor, and back when it
  returns. A monitor whose input cannot be read counts as showing this computer. If a monitor is switched with its own
  button, the change is noticed when the keyboard or mouse next arrives here or the screen layout changes.
- `monitor = "<name>"` is bound to that monitor: it works even while the monitor shows another computer, as long as the
  operating system keeps it on the desktop; if it leaves the desktop the zone waits and works again when it returns.
- If both fall on the same place, the one bound to the monitor works. In duplicate mode two monitors are one screen: the
  main screen's zone works and `type = "area"` waits.
- In the app: Edges and corners → **Bound to** (Desktop | Monitor). An edge or corner added with + in the drawing is bound
  to the desktop; choose **Monitor** for a single monitor. A + between two monitors binds to that monitor directly.
- To leave a monitor out of switching on this computer only, add `unused_displays = ["left"]` to `[general]` in
  `config_<Name>.toml` (in the app: Arrange my desk → click the monitor → **use for switching**). Edges, keys and
  buttons do not switch it from this computer, the desktop edge is computed without it, and triggers bound to it wait.
  Other computers are not affected.
- If one computer has both Windows and Linux (dual boot): Arrange my desk → click the computer → Operating system →
  **Windows and Linux (dual boot)**. Both use the same key, name and monitor inputs; screens, edges and corners are in each
  system's own file (`config_<Name>-Windows.toml`, `config_<Name>-Linux.toml`). The service reads the file of the running
  system; in the shared folder and the flying clipboard the computer appears as “Name (Windows)” or “Name (Linux)”.
- With several monitors use `rightmost` / `leftmost` instead of numbers (`0`, `1`); GNOME may
  change monitor numbers from session to session.
- If an edge or corner falls where two monitors meet, the pointer does not stop there. The
  `where` output and the log mark this with `!!`.

If `displays = [...]` or `layout = "..."` is added to a zone, the monitors switch too. If
`target_channel` is this computer's own channel (or only `layout` is given), the zone does not
move the keyboard/mouse, it only switches the monitors; see [Monitors](#monitorler).

<a id="kisayollar"></a>

### Hotkeys (`[[hotkey]]`)

Hotkeys are in `common_config.toml` (the same on all computers). Hotkeys valid on only one computer are
written in that computer's `config_<Name>.toml` and added to the shared ones.

Hotkeys are handled inside the service and defined in the config file. The syntax is the same
on every platform:

```toml
[[hotkey]]
keys = "ctrl+alt+shift+1"     # modifiers: ctrl, alt, shift, super (win)
target_channel = 1
# devices = ["mouse"]         # optional: move only the mouse
# no_screen = "devices"       # no monitor chosen, no screen at the target: "display" | "devices" (see Zones)
```

- **Main key:** letter, digit, `f1`..`f24`, arrow keys, `home`, `end`, `pageup`, `pagedown`,
  `insert`, `delete`, `space`, `tab`, `escape`, `pause`, `scrolllock`, `backspace`, `enter`.
  Letters and digits must be used with at least one modifier.
- **When the switch happens:** After the keys are released; no Ctrl/Alt stays stuck when you
  come back to the other computer.
- **Windows:** Registered with `RegisterHotKey`. On keyboard layouts where AltGr = Ctrl+Alt
  (e.g. Turkish Q), Ctrl+Alt+digit blocks the AltGr characters (`@`, `#`, `$`); add Shift.
- **Ubuntu (GNOME):** The hotkey is registered by the GNOME helper extension. A combination
  that conflicts with GNOME's own shortcuts cannot be registered; the log says so.
- **Other Linux desktops (X11/Hyprland):** No in-service hotkeys. Add the `switch` command
  with its full path in the desktop's keyboard shortcut settings, e.g.
  `/usr/bin/python3 /home/USER/.local/share/kovmate/scripts/kovmate.py switch 1`.
  `~` does not work in shortcut commands.

<a id="switch-keys"></a>

### Quick Switch keys

#### `quick_switch_mode = "control"`

When the 1/2/3 keys on the keyboard are pressed, the keyboard does not switch by itself. The key
is diverted to the service with HID++ `REPROG_CONTROLS_V4` (`0x1B04`); the service moves
**the keyboard and the mouse together** to the pressed channel. The target is known exactly,
the switch is instant, and the keyboard going to sleep does not move the mouse. Keys, edges and
hotkeys follow the same rule:

- If the trigger names monitors (`[quick_switch.N]`, or the zone's or hotkey's `displays` /
  `layout`), those monitors switch.
- If it names none and the target computer has no screen at that moment, that computer's primary
  monitor switches too (`[[computer]]` `primary`; if unknown or not connected to N, the first monitor with an input for N). If the
  target already has a screen, only the keyboard and mouse switch. A laptop's own screen counts as
  a screen.
- Pressing key N again while the keyboard is already on computer N (second stage): if
  `repeat_displays` / `repeat_layout` are not written, every monitor with an input for this
  computer switches here. There is no time limit between the two presses.
- For an edge or hotkey without monitors, the settings page asks "if X has no screen"
  (`no_screen`): switch that computer's primary monitor too, or only the keyboard and mouse. It is never
  asked at switch time; if unanswered, the primary monitor switches too and the Config preview warns. If the keyboard cannot divert the keys, they do the keyboard's own job
(only the keyboard switches) and a warning is logged.

```toml
[general]
quick_switch_mode = "control"                  # "control" (default) | "native"
quick_switch_devices = ["keyboard", "mouse"]   # devices that switch on a key press
# quick_switch_cids = [0x00D1, 0x00D2, 0x00D3] # if the key codes differ
```

To check it:

1. While the keyboard is on a computer, run `check-quick-switch` there. The command says whether
   the keys can be captured and runs a 20-second live test. First press that computer's own
   channel key; the keyboard must not switch during the test.
2. If the test fails (the keyboard does not support it), you can set `quick_switch_mode = "native"`
   on **all computers** and restart the services.

Things to know:

- The keys are released before the keyboard leaves; the service on the destination computer
  captures them again. If no service runs on that computer, the keys work normally there.
- `kovmate stop`, `disable`, `restart` and `uninstall` shut the service down properly;
  the keys are released. If the service stops abruptly (Task Manager, crash), the keys may not
  work on that computer. `kovmate release-keys`, starting the service or turning the
  keyboard off and on restores them.
- If the keys cannot be captured and `follow_keyboard = true`, keyboard follow works as a
  fallback.

#### `follow_keyboard = true` (keyboard follow)

The Quick Switch keys work normally; when the keyboard leaves, the mouse follows it. The receiver
sees that the keyboard left but cannot see **where** it went. Without a network this is solved
like this:

1. When the keyboard leaves, the service writes a note "sent from channel X by keyboard follow"
   into the mouse's memory (HID++ `CHANGE_HOST` cookies) and sends the mouse to
   `follow_keyboard_target`.
2. If the keyboard is not on the computer the mouse arrives at, the service there reads the note
   and passes the mouse on to the only remaining computer. On a wrong guess the mouse makes one
   extra stop and the switch takes a little longer.

Requirements: `follow_keyboard = true` on **all computers**, and the mouse passing the
`check-follow` test. If the mouse fails the test, it always goes to `follow_keyboard_target`.

Note: Some keyboards also report "disconnected" when going to sleep; in that case the mouse
switches by itself. There is no such problem in `control` mode.

<a id="guvenlik"></a>

#### Safety and pausing

With wrong settings (e.g. an edge to a computer that doesn't exist yet) the keyboard and mouse could
go to a channel you can't bring them back from. Three safeguards prevent this:

1. **No automatic switch to an unseen computer** (`safe_targets = true`, the default; Behavior). The
   service leaves a “kovmate runs on this channel” mark on each device (CHANGE_HOST cookie). Edges and
   corners, the “no monitor left” rule and mouse follow do not take the keyboard and mouse to a
   channel without that mark; the zone's monitors don't switch either, and a warning is logged. The
   Quick Switch key, hotkeys and the buttons on Home still switch (a key pressed on purpose). A new computer
   is recognized once the devices go there (e.g. with the Quick Switch key) while kovmate runs on it.
   Older devices without cookies are not checked. Each computer also records the marks it saw on the
   device (`settings/seen_channels.json`): if the cookies are wiped when the device is
   turned off and on, switching to a channel seen before is not blocked. A mark is written once per
   device and channel (read first), and the record only when a new channel is learned, so the
   device memory doesn't wear out. Diagnostics → **Read device memory** (`kovmate cookies`) only
   reads and shows the marks.
2. **Pause the service**: on Home, in the Service card, “Pause 15 min”, “1 hour”, “Until resumed” and
   “Resume”; on the command line `kovmate pause [minutes]` / `kovmate resume`. Restarting the service
   removes the pause.
3. **Hold after the mouse returns by its own button**: when the mouse comes back without the
   keyboard, edges and corners that move the keyboard and mouse don't work for 30 s, so touching the
   screen edge doesn't send it straight back.

<a id="fare-gecis"></a>

#### Switching with the mouse

**The channel button under the mouse** switches the mouse by itself. On some models the service captures it
and moves keyboard, mouse and monitor together to the next computer, like a Quick Switch key. On
models where it cannot be captured, a monitor chain is used (`follow_mouse = true`, the default; in the app: Switch triggers › Keyboard and Mouse):

1. The mouse moves to B with its channel button. B's service sees the mouse and, if the keyboard did
   not come, pulls its own primary monitor (or the first monitor with an input for B that shows another
   computer) to B.
2. When the mouse leaves A, A's service watches the monitors for a few seconds. If a monitor's input
   changed to another computer, it sends the keyboard there too. If the mouse just went to sleep,
   no monitor changes and nothing happens.

If the keyboard is asleep at the moment of the switch, the mouse and monitor go first; when the keyboard wakes up (press any
key) it is sent to the same computer. If the mouse comes back in the meantime, the keyboard stays where it is.

It also works with three computers and two monitors: A looks at any monitor change, not only at
monitors that showed A. The service must be running on both computers.

**Thumb (gesture) button** (`mouse_switch_button = "gesture"`, off by default): pressing it moves the
keyboard, mouse and monitor to the next computer, like a Quick Switch key. While on, the button's own
function (assignments made in the mouse's own software) does not work. Another button can be given by its control code; the
mouse's divertable controls are marked with `*` in the full diagnostics and in
`kovmate check-quick-switch`. If newer models list the channel button as divertable, it can be used
the same way.

<a id="monitorler"></a>

### Monitors (`[[display]]`, `[[layout]]`)

The monitor input source is switched with VESA DDC/CI (VCP `0x60`): on Windows the system's
`dxva2.dll`, on Linux the graphics card's I²C buses are used. No extra program (ControlMyMonitor,
ddcutil) is needed. The Linux installer sets up the needed permission (`i2c-dev` and a udev rule)
itself.

#### 1. Identify the monitors

On each computer run `kovmate display list`. Note the serial numbers and which input each
computer is connected to (e.g. Ubuntu DisplayPort-1, Windows HDMI-1). Tell monitors of the same
model apart by serial number; the index and the `DISPLAY1/2` names on Windows may change when
the display settings (Extend/Duplicate) change.

#### 2. Define them in the config

This section can be identical in every computer's config:

```toml
[[display]]
name = "left"
match = "SERIAL-LEFT"                     # serial number (recommended), model or connector name
inputs = { 1 = "hdmi1", 2 = "dp1" }    # channel -> this monitor's input for that computer (one computer per input)
# force = false                        # true: send the command even if already on that input

[[display]]
name = "right"
match = "SERIAL-RIGHT"
inputs = { 1 = "hdmi1", 2 = "dp1" }

[[layout]]                             # named layout: which monitor shows which channel
name = "mixed"
displays = { left = 2, right = 1 }

[[layout]]
name = "both-windows"
displays = { left = 1, right = 1 }     # all monitors to channel 1: keyboard and mouse move too
# move_devices = false                 # do not move them
```

The number of monitors and computers is not limited (up to 3 channels). Write only the channels
each monitor is connected to.

#### 3. Bind them to triggers

| Where | Setting | Effect |
|---|---|---|
| `[[hotkey]]`, `[[zone]]` | `displays = ["right"]` | These monitors switch to the target channel along with the keyboard/mouse |
| `[[hotkey]]`, `[[zone]]` | `layout = "mixed"` | The layout is applied |
| `[[hotkey]]`, `[[zone]]` | only `layout` (no `target_channel`) | Monitors only; keyboard/mouse stay. If the layout switches **all monitors to one computer**, the keyboard and mouse move there too (turn off with `move_devices = false`). “Apply a monitor placement” in the app and the `display layout` command behave the same way. |
| General rule | — | If a trigger (hotkey, zone, Quick Switch, app button, `display switch N`) switches **all defined monitors to a single other computer**, the keyboard and mouse move there too; otherwise the only way back would be the Quick Switch key on the keyboard. In addition, after every monitor switch (manual input changes included) **the inputs of the monitors connected to this computer are read**; if they all show the same other computer, the keyboard and mouse move there too (not if a monitor's input can't be read). Turn this off with `devices_follow_displays = false` (`common_config.toml`; in the app: Behavior). `move_devices = false` in a layout turns both off for that layout. |
| Check their places | — | Below the desk drawing on Home and above the monitors in Arrange my desk. The monitor you click dims on your desk for two seconds. If the monitors are extended and their order on your desk differs from the display settings, kovmate suggests opening the display settings; once you correct them there, it picks up the new places by itself. |
| Duplicate mode | — (detected automatically) | If a computer's monitors are in **duplicate** mode (Windows: "Duplicate these displays"; Linux: same image in GNOME/X11), that computer counts them as one screen. Switches still move only the monitors named in the trigger; the other one keeps showing this computer. Zones defined at another screen position never trigger in duplicate mode; the service log and the app (Edges and corners, Detect) warn about them. In this mode the operating system does not say which monitor is on the left: choose **Check their places** in Arrange my desk, the monitor you click dims on your desk for two seconds; if the order in the drawing is reversed, swap it with ⇄. With three or more monitors press **Start**: they dim one after another and each time you click the place of the one that dimmed. If some stand above others, tick **Some monitors are stacked** (with two monitors: **They are stacked**). |
| Manual switch | `primary = "sag"` (`common_config.toml` `[[computer]]`) | On a manual switch (the “Keyboard and mouse →” button on the Home page or `switch N`), if no monitor is on the target computer its primary monitor moves there too (so the keyboard and mouse don't end up on a computer with no screen). Not written by hand: on Save each computer writes the primary monitor set in its operating system; after changing the primary, save on that computer again and share the common file. If unknown, the first monitor with an input for the target channel moves. |
| `[[hotkey]]`, `[[zone]]` | `target_channel` = this computer + `displays` | Pulls the monitors to this computer; keyboard/mouse stay |
| `[quick_switch.N]` | `displays`, `layout` | When Quick Switch N is pressed |
| `[quick_switch.N]` | `repeat_displays`, `repeat_layout` | When N is pressed again while already on channel N |

The `[quick_switch.N]` settings work when `quick_switch_mode = "control"` (only then do we know
which channel's key was pressed).

Example: Ubuntu on both monitors, Windows only on the right one.

```toml
[quick_switch.1]              # 1: keyboard/mouse and the right monitor to Windows; left stays on Ubuntu
displays = ["right"]

[quick_switch.2]              # 2: keyboard/mouse to Ubuntu; the right monitor stays on Windows
displays = []
repeat_displays = ["right"]  # pressing 2 again while on Ubuntu brings the right monitor to Ubuntu too
```

The same line is used in a mouse zone. Example: when switching from the top right corner on
Ubuntu to channel 1, the right monitor should go to Windows too while the left one stays on Ubuntu:

```toml
[[zone]]
name = "Top right corner"
type = "rect"
x = 1915
y = 0
w = 6
h = 6
monitor = "leftmost"
target_channel = 1
dwell_ms = 400
displays = ["right"]         # new line; without it the monitors are left alone
```

The `kovmate check` output shows `+ displays right -> channel 1` next to the zone.

#### Bringing a monitor to this computer with just the mouse

Example: on Ubuntu (channel 2), when the mouse reaches the right edge of the left monitor, the
right monitor should switch to Ubuntu as well; the keyboard/mouse stay. It is the mouse version
of pressing Quick Switch 2 twice. The target channel is this computer's own channel:

```toml
[[zone]]
name = "Bring the right monitor to Ubuntu"
type = "edge"
edge = "right"
monitor = "leftmost"
span = [0.1, 0.9]            # avoid overlapping the other zones in the corners
target_channel = 2           # this computer: keyboard/mouse do not switch
displays = ["right"]
dwell_ms = 400
```

If the monitor is already on Ubuntu's input, no command is sent (see below). These zones only
write to the log when the monitor actually switches.

Where to put the zone depends on whether Ubuntu still sees the right monitor while it shows
Windows. While the right monitor is on Windows, run `kovmate where` on Ubuntu:

- **If one monitor is listed** (the DisplayPort link drops when the monitor switches to HDMI):
  the example above is right; the right edge of the left monitor is a real screen edge.
- **If two monitors are listed** (Ubuntu still includes the right monitor in the desktop): the
  pointer does not stop at the right edge of the left monitor, it moves on to the invisible
  right monitor. Then put the zone on the right monitor's area:

  ```toml
  [[zone]]
  name = "Bring the right monitor to Ubuntu"
  type = "rect"
  x = 1920                   # top left corner of the right monitor (from the where output)
  y = 0
  w = 1920
  h = 1080
  target_channel = 2
  displays = ["right"]
  dwell_ms = 400
  ```

  When the pointer moves to the invisible right monitor and stays 400 ms, the monitor is brought
  to Ubuntu. While the right monitor is already on Ubuntu, its input is read every time the
  pointer enters, but no command is sent.

  Even if the zone covers the whole monitor, other zones on the same monitor (e.g. switching to
  another computer from the right edge) keep working: zones that move keyboard/mouse take
  priority and display-only zones do not block the others. A display-only zone triggers again
  when the pointer leaves it and enters again.

  `dwell_ms`: if you keep it short (e.g. `100`), the monitor is taken as soon as you cross the
  border, but also when the pointer slips to the right by accident and the Windows screen goes
  away. `300`–`500` requires a deliberate pause.

#### Things to know

- **The command is only sent when needed.** The monitor's current input is read first. If the
  monitor is already on the requested input, no command is sent; the log says
  `Displays already on the right input, no command sent: ...`. If the input cannot be read, the
  command is sent anyway.
  - To always send: `display_force = true` in `[general]` (all monitors) or `force = true` in
    `[[display]]` (only that monitor). Default `false`. `force` in `[[display]]` overrides the
    general setting for that monitor.
  - By hand: `display set -f SERIAL-RIGHT hdmi1`.
  - `force = true` is meant for monitors that report their input incorrectly.
- The command to a monitor is sent by the computer where the key was pressed; that monitor's
  cable must be connected to this computer. If not, that monitor is skipped and it is logged.
- Some monitors only accept the command from the input they are currently showing. You cannot
  call these monitors back from another computer. Try once with `display set`.
- On Windows, if the display is in "Extend" mode, the monitor showing Ubuntu still counts as part
  of the Windows desktop; if the mouse or a window goes over there, it becomes invisible.

[↑ Contents](#icindekiler)

---

<a id="sorunlar"></a>

## 5. Problems

<a id="hata-ayiklama"></a>

### Debugging

When a switch does not behave as expected, look at the log first. The service writes every event
(zone, hotkey, Quick Switch, monitor, error) to the log with its time.

#### 1. Quick look (same on Linux and Windows)

| Command | What it shows |
|---|---|
| `kovmate status` | Is the service running, does it start at login, version, last 10 log lines |
| `kovmate log -n 100` | The last 100 lines of the log |
| `kovmate log -f` | Follows the log live (quit with Ctrl+C) |
| `kovmate check` | Config errors; which zone, hotkey, display and Quick Switch settings will be used |

The most useful method: open `kovmate log -f` in a window, repeat the problematic switch
and look at the lines that appear at that moment.

#### 2. Linux: journalctl

The service is a systemd **user** service (`--user`); the log is in journald. No `sudo` needed.

```bash
journalctl --user -u kovmate -f                    # follow live
journalctl --user -u kovmate -b                    # since this boot
journalctl --user -u kovmate --since "10 min ago"  # last 10 minutes
journalctl --user -u kovmate --since "08:30" --until "08:45"
journalctl --user -u kovmate -p warning            # warnings and errors only
journalctl --user -u kovmate -b > kovmate-log.txt       # save to a file (to share)
systemctl --user status kovmate                    # service status, exit code
```

If the service crashes, systemd restarts it after 5 seconds. In the `systemctl --user status`
output, the `Active:` line and the `Traceback` lines in the log show the reason for the crash.

#### 3. Windows: log file

The log file is at `%LOCALAPPDATA%\kovmate\logs\service.log` (the `log.txt` of older versions is
moved on first start). Old entries are deleted according to the retention setting (System → Service and Diagnostics → Logs → Logging).
If the service stops with an unexpected error, the details (traceback) are written to this file too.

```powershell
Get-Content "$env:LOCALAPPDATA\kovmate\logs\service.log" -Wait -Tail 50       # follow live
Select-String "$env:LOCALAPPDATA\kovmate\logs\service.log" -Pattern "WARNING|ERROR"
notepad "$env:LOCALAPPDATA\kovmate\logs\service.log"
```

<a id="tani"></a>

#### Logs folder and full diagnostics

Everything needed to understand a problem is in one folder: **`logs/`** in the
config folder (Windows `%LOCALAPPDATA%\kovmate\logs`, Linux `~/.config/kovmate/logs`).

| File | Contents |
|---|---|
| `service.log` | Service log (on Linux in addition to journald) |
| `activity_log.jsonl` | Every action done from the app (command, save, import …) and its output |
| `install-<date>-<action>.log` | Output of an install/update/uninstall done from the browser (on Windows also `install-web-*.log`: the installer server's diagnostic log) |
| `diagnose-<date>.txt` | **Full diagnostics** report (last 10) |
| `kovmate-diagnostics-<computer>-<date>.md` | Single-file diagnostics: report + logs + config, Markdown (last 5) |

**Full diagnostics:** in the app **System → Service and Diagnostics → Diagnostics → Full diagnostics → Run diagnostics**, or `kovmate diagnose`.
Version, system, paths, settings.json, config check, activation, receiver/Bluetooth/keyboard/mouse/monitors
(built-in display, DDC/CI reads), screen layout, service status, the last 300 log lines, recent actions and
install logs are written into one report. When reporting a problem, send the single file created by
**Download diagnostics package (zip)** (or `kovmate diagnose --zip`); it contains the `logs/` folder and the
config files. Zipping the `logs/` folder by hand is enough too.

**Short diagnostics:** if you can't send a file, use the **System → Service and Diagnostics → Diagnostics → Short diagnostics** tab. Pick the period (last
10 minutes, 30 minutes, 1 hour) and press **Show short diagnostics**: findings first, then status, settings and the log of
that period in about 60 lines; a repeated warning is written once with its count. Read the text, then take it with **Copy**.
Computer and user names, monitor serial numbers, network paths and addresses are hidden; the names you gave to monitors,
zones and presets stay as they are. It works best right after the problem happens.

**If a zip can't be sent** (e.g. a company network blocks file uploads): **Download as a single file (.md)**
or **Copy to clipboard (.md)** (or `kovmate diagnose --md`). The same information (the full diagnostics report,
the logs in `logs/`, the config files, settings.json) is collected in one Markdown text and also written to the
`logs/` folder; you can paste the text into an email or a chat. Only the last part of long logs is included
(last 1500 lines / 200 KB per file; a shortened file is marked).

#### 4. Verbose mode (debug)

The normal log only records important events. For details such as connection notifications,
keyboard follow and hotkey queries, stop the service and run it in the foreground with `-v`:

```
kovmate stop
kovmate -v run
```

The log streams to the screen. Reproduce the problem, then stop with Ctrl+C and start the
service again: `kovmate start`. If you close the window instead of pressing Ctrl+C, the
Quick Switch keys may stay captured; in that case run `kovmate release-keys`.

On Linux, to also write the screen output to a file: `kovmate -v run 2>&1 | tee kovmate-debug.txt`.

#### 5. Testing the hardware piece by piece

Stop the service (`kovmate stop`) and test the parts separately with these commands:

| Command | What it verifies |
|---|---|
| `kovmate list` | Is the receiver found, are the keyboard/mouse visible, this computer's channel |
| `kovmate where` | Monitor coordinates, zones and the live pointer position |
| `kovmate switch 1` | Keyboard/mouse channel change (independent of the service) |
| `kovmate check-quick-switch` | Can the Quick Switch keys be captured |
| `kovmate check-follow` | Does the mouse support the redirect used by keyboard follow |
| `kovmate display list` | Are the monitors visible over DDC/CI, their current inputs |
| `kovmate display set SERIAL-RIGHT hdmi1` | Does a single monitor's input change |
| `kovmate display diag` | Linux: I²C diagnostics if no monitor is found |

#### 6. What to look for in the log

When starting, the service writes lines like these; a missing line shows where the problem is:

```
kovmate v2.1
Configuration: /home/user/.config/kovmate/config/config_<Name>.toml
Receiver: /dev/hidraw3 (…)
Pointer backend: gnome
Quick Switch mode: control (keys are captured, keyboard + mouse switch together)
Active channels: 1, 2, 3
Hotkey: ctrl+alt+shift+1 -> channel 1
Hotkey: ctrl+alt+shift+u -> layout 'ikisi-ubuntu'
Keyboard connected, Quick Switch keys ready (<keyboard>): channel 1, 2, 3
Monitors: ...  (primary: 0)
```

Expected lines for each event:

| Event | Expected lines |
|---|---|
| The mouse entered a zone | `Zone 'Top right corner' (1919,2) triggered` → `-> channel 1: <keyboard>, <mouse>` |
| Hotkey | `Hotkey ctrl+alt+shift+1 -> channel 1` → `-> channel 1: ...` |
| Quick Switch key | `Quick Switch 1 pressed -> channel 1` → `-> channel 1: ...` |
| Monitor switch | `Displays: right -> HDMI-1 (channel 1)` or, if the monitor is already there, `Displays already on the right input, no command sent: right (HDMI-1)` |
| Screen lock | `locked: zones and hotkeys paused` |

Common warnings and what they mean:

| Line | Meaning |
|---|---|
| `No USB receiver found` / `permission denied` | The receiver is not plugged in or there is no udev permission (on Linux unplug and replug the receiver) |
| `Could not register hotkey ...` | The hotkey is used by another application or by GNOME |
| `Could not reach the GNOME extension` | No logout/login after installation |
| `... not found on this computer, skipped (slot N: offline ...)` | The device is on another computer or off at that moment; the switch command could not be sent to it. The reason is in parentheses: `offline` (on another computer/off), `response timed out` (connected but busy; the service retries by itself) |
| `Display 'right' (...) not found on this computer` | The monitor's cable is not connected to this computer or DDC/CI is off |
| `Could not switch display 'right'` | The monitor rejected the DDC command; try by hand with `display set` |
| `Cannot read the pointer, zones paused` | The desktop session is locked/changing; may be temporary |

#### 7. When reporting a problem

Send these together:

- What you did and what you expected, with the approximate time (e.g. "at 08:40 I went to the
  top right corner, the right monitor did not switch").
- The output of `kovmate check`.
- The **diagnostics package** (System → Service and Diagnostics → Diagnostics → Download diagnostics package, or `kovmate diagnose --zip`):
  logs, activity log, install logs and config in one zip. Or zip the `logs/` folder.
- If possible, verbose output of the same event taken with `kovmate -v run`.

<a id="sorun-giderme"></a>

### Troubleshooting

- **`Failed to connect to user scope bus` / `$DBUS_SESSION_BUS_ADDRESS and $XDG_RUNTIME_DIR not
  defined` (Linux):** The command was run from a terminal that cannot reach the desktop
  session's service manager (`systemd --user`). Causes and solutions:
  - **`sudo bash scripts/install-linux.sh` or `sudo kovmate ...`:** run without sudo. The installer
    and the commands now stop and say so when run as root.
  - **`su - user` or SSH:** If the desktop session is open, the program finds the session by
    itself. If not, the files are installed but the service cannot be started. Log in to the
    desktop and run `kovmate enable` in a terminal there.
- **"Receiver not found" / permission error (Linux):** after the udev rule is installed, unplug
  and replug the receiver. Check access with `ls -l /dev/hidraw*` and `getfacl /dev/hidrawN`.
- **`list` shows no devices:** A device only responds while it is connected to this computer.
  If several keyboards or mice are paired, select them by name in the `[devices]` section with
  `keyboard = "<name>"` / `mouse = "<name>"`.
- **Command not found on Windows:** After installation open a **new** PowerShell / command
  prompt window; the PATH change does not reach windows that are already open.
- **The command gives old errors such as "invalid literal":** The installed file is old. As in
  [Updating](#guncelleme), extract the zip into an empty folder and run the installer again.
- **The keyboard and mouse maker's own software:**
  - They can run at the same time as zone and hotkey switching; this tool uses a different HID++
    software ID (`0x0D`).
  - In `control` mode, if these programs also change the keyboard's key settings, they may
    interfere with each other. If there is a problem, close them first and try again.
- **Ubuntu 20.04 and newer USB receivers:** The standard 20.04 kernel (5.4) may not include the
  driver that recognizes newer receivers. The keyboard/mouse still work and this tool
  is not affected because it talks to the receiver directly; if you have problems, install the
  HWE kernel (`sudo apt install linux-generic-hwe-20.04`).
- **Monitor not found / input does not change:**
  - DDC/CI must be enabled in the monitor menu.
  - On Linux log out and back in once after installation; if the problem persists, look at the
    `kovmate display diag` output.
  - Some Linux systems with NVIDIA need a driver setting: write
    `options nvidia NVreg_RegistryDwords=RMUseSwI2c=0x01;RMI2cSpeed=100` into
    `/etc/modprobe.d/nvidia-i2c.conf` and reboot.
- **More than one receiver:** The service uses the first receiver it finds on each computer. If
  the keyboard and mouse are on different receivers, it manages only one of them.

[↑ Contents](#icindekiler)

---

<sub>kovmate · [Back to top](#top)</sub>

<sub>Sends commands to the keyboard, mouse and monitors; use at your own risk.</sub>
