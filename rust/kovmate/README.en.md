# kovmate (trial version without Python)

**Version 27.01.1** · Linux + Windows (64-bit, x86-64) · [Türkçe](README.md)

Moves a keyboard and mouse that can switch channels between computers; optionally it switches the monitor inputs at the same time.
This package is the **trial version** of kovmate as a single program file: no Python needed, and setup never connects to the
internet. The app, the commands and the config files are the same as in the Python version.

## Installation

Extract the zip into an **empty folder** (it does not run from inside the zip). The installation page opens in the browser; press
**Install**.

- **Windows:** double-click `Install-Windows.cmd`. No admin rights needed.
- **Linux:** right-click `Install-Linux.sh` and choose **Run as a Program**. The sudo password is asked for the device permissions.

From the command line (on Linux without `sudo`):

```
bash scripts/install-linux.sh --lang en [--channel 1|2|3]
powershell -ExecutionPolicy Bypass -File .\scripts\install-windows.ps1 -Lang en [-Channel 1]
```

**Windows warning:** the program files are not signed yet. Windows or security software may show a warning about an unrecognized
program, and a company computer may not allow it to run. In that case leave the decision to whoever manages the computer; you can
keep using the Python version.

## If the Python version is installed

The same setup installs over it (from version 26.12; if yours is older, update the Python version to 26.12 first). The service of
the Python version is stopped and its program files are deleted. The config and the settings stay as they are; they are first copied
to `config_backup/before_v27.01.1_<date>/`. The keyboard, the mouse and the shared folder work together with the Python version on
other computers; you do not have to change all computers at once.

## Going back to the Python version

The config is kept in both directions.

1. Uninstall this version: `kovmate uninstall` (the config stays). On Windows, Start menu → kovmate → Uninstall kovmate works too; do
   not tick “Also delete the settings and the config history”.
2. Install the **setup** package of the Python version (`kovmate-setup-v…zip`):
   <https://kemalover.github.io/kovmate-releases/>

If you install it over this version on Windows without uninstalling, the Python version also works: the service of this version closes
by itself within a few seconds, and the `kovmate` command opens the Python version. The unused `kovmate.exe` and `kovmatew.exe` stay in
the program folder.

## Updating and uninstalling

- **Updating:** **System → About → Update** in the app, or extract the new zip into an empty folder and run the installation again.
  This version only gets its own updates; it does not go back to the Python version by itself. On a closed network, copy the
  `rust/` folder of the download site to your own server or shared folder and enter that place as the **Custom source**.
- If the package is older than the installed version, setup stops (exit code 3); to install it anyway: `--force` / `-Force`.
- **Uninstalling:** `kovmate uninstall`; `--purge` also deletes the config and its history.

## Usage

Open the app from the Start / applications menu or with `kovmate setup`. On the first installation the **Set up my desk** steps open.
List of commands: `kovmate --help`. If something goes wrong: System → Service and Diagnostics → Diagnostics → **Short diagnostics** or
**Full diagnostics**.

| In the package | Contents |
|---|---|
| `bin/` | The program: `kovmate` (Linux), `kovmate.exe` and `kovmatew.exe` without a window (Windows) |
| `scripts/` | Setup scripts |
| `data/` | Installation page, app interface, language file, udev/systemd files, GNOME extension |
| `examples/` | Example config files; the program does not use them |
