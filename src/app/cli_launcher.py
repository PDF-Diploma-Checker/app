"""What the executable of the terminal version runs in a build (DiplomaChecker-cli.spec). Like app/launcher.py it stays
this small: everything else is plain files in _internal, so an update can change our code without the executable."""

from app.cli import run

run()
