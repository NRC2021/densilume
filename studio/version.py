"""The app version, typed in exactly one place (issue #388).

Stdlib only and no GTK import, so any module can read it. The About
window shows it, and ``install.sh`` reads this line to write the desktop
entry. Change the number here and nowhere else; the docs that state the
current version are updated by hand.
"""

VERSION = "1.1.2"
