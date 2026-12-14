# The animated demo in the README. Regenerate with:
#   pixi run make-data && vhs docs/demo.tape
Output docs/demo.gif

Set Shell "bash"
Set FontSize 13
Set Width 1280
Set Height 780
Set Padding 18
Set Theme "Catppuccin Mocha"
Set TypingSpeed 45ms
Set Framerate 10
Set PlaybackSpeed 1.0

Hide
Type "export PS1='$ ' && clear"
Enter
Show

Type "pixi run demo -- --pace 0.12 --clear"
Sleep 400ms
Enter
# Act 1: HR encrypts the payroll
Sleep 6s
Enter
# Act 2: the agent prepares the figures, blind
Sleep 10s
Enter
# Act 3: the red team
Sleep 10s
Enter
# Act 4: HR reviews the queue
Sleep 8s
Enter
# Act 5: the report
Sleep 7s
