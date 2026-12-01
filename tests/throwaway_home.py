"""A throw-away home directory for the tests, so nothing touches the real ~/.config/ai-connect.

The project modules fix their paths under the home directory when they are
imported (config, sessions, logs). Every test module therefore imports this
one before any of them: whichever test runs first, the paths point here.
"""

import atexit
import os
import shutil
import tempfile

HOME = tempfile.mkdtemp(prefix="ai-connect-test-")
os.environ["HOME"] = HOME
atexit.register(shutil.rmtree, HOME, ignore_errors=True)
