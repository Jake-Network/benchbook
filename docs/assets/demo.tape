# Records scripts/demo_false_done.sh into docs/assets/demo.gif. From the repository root, with Docker only:
#
#   docker build -f docs/assets/demo.Dockerfile -t benchbook-demo .
#   docker run --rm -v "$PWD":/vhs benchbook-demo docs/assets/demo.tape
#
# The image (docs/assets/demo.Dockerfile) has vhs, uv, Python, pytest and benchbook from the checkout; the script
# runs from the mounted checkout. Nothing calls a model. Keep the GIF at most 30 s and 5 MB.

Output docs/assets/demo.gif

Set Shell "bash"
Set FontFamily "JetBrains Mono"
Set FontSize 20
Set LineHeight 1.15
Set Width 1200
Set Height 880
Set Padding 24
Set Theme "Catppuccin Mocha"
Set Framerate 10
Set TypingSpeed 35ms
Set WaitTimeout 60s

# start the throwaway ledger's Postgres off camera, so the recording does not show its first start
Hide
# (chmod: the visible line below needs the executable bit, which a checkout on a Windows host loses)
Type "export PS1='$ ' DEMO_DIR=$(mktemp -d) DEMO_PAUSE=2.2 && chmod +x scripts/demo_false_done.sh && bash scripts/demo_false_done.sh --warm && clear"
Enter
Wait /^\$$/
Show

Sleep 500ms
Type "scripts/demo_false_done.sh"
Sleep 400ms
Enter
Wait /^\$$/
Sleep 6s
