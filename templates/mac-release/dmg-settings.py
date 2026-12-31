"""Default Finder layout for the managed Mac installer, evaluated by dmgbuild."""

from pathlib import Path

app = Path(defines["app"])
format = "ULMO"
filesystem = "HFS+"
files = [str(app)]
symlinks = {"Applications": "/Applications"}
window_rect = ((160, 160), (640, 420))
icon_size = 128
text_size = 14
icon_locations = {app.name: (155, 182), "Applications": (485, 182)}
show_icon_preview = True
if "background" in defines:
    background = defines["background"]
app_icon = app / "Contents/Resources/AppIcon.icns"
if app_icon.exists():
    icon = str(app_icon)
