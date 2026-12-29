# simple-claude-tabs
Simple Claude tab manager. 

![Demo: tabs change color as sessions finish or need input, then get clicked, linked, renamed and moved](demo.gif)

## Colors

| Color | Meaning |
|---|---|
| Purple | Thinking |
| Pale yellow | Finished, and you haven't looked yet. Turns grey once you focus that terminal. |
| Rust | Waiting for you: a permission or a question |
| Grey | Idle, nothing new |

## Using it

- **Click** a tab to bring its terminal forward, including the right tab inside a terminal window.
- **Double-click** to rename it. An empty name brings back the automatic one.
- **Drag a tab onto another** to link them. If they're already linked, this unlinks the one you dragged.
- **Right-click** to rename, unlink, switch screen edges or close.

## Install

Needs Linux with X11 and Python 3. On Debian or Ubuntu:

```sh
sudo apt install python3-gi python3-gi-cairo gir1.2-gtk-3.0 gir1.2-wnck-3.0
git clone https://github.com/xiaziyna/simple-claude-tabs
/usr/bin/python3 simple-claude-tabs/claude_tabs.py
```

To start it when you log in, run this from the folder that contains `simple-claude-tabs`:

```sh
mkdir -p ~/.config/autostart
cat > ~/.config/autostart/claude-tabs.desktop <<EOF
[Desktop Entry]
Type=Application
Name=Claude tabs
Exec=/usr/bin/python3 "$PWD/simple-claude-tabs/claude_tabs.py"
EOF
```

Delete that file to stop it.

## How it works

Claude Code keeps a small status file for each open session in `~/.claude/sessions`. The strip reads those once a second and never changes them. It makes no network requests. Your labels, links and position are saved in `~/.config/claude-tabs/state.json`.
Run the tests with `/usr/bin/python3 test_logic.py`.

This is an unofficial project, not made by Anthropic.
