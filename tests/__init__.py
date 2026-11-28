import atexit
import os
import shutil
import sys
import tempfile

# Most tests were written against the Turkish user interface; tests of the English
# one (the default outside a Turkish locale) ask for it explicitly. Code that runs
# in the test process itself reads its language from here.
os.environ["NLSH_LANG"] = "tr"

# Code that runs in the test process (doctor, a Broker without an injected context, the
# Windows SystemContext's Start-menu cache start-apps.json) never writes into the user's
# real cache; on Windows the undo journal and the reminders' state stay out of
# %LOCALAPPDATA%\nlsh\state too. Child processes get their own (tests/helpers.isolated_env).
_TMP = tempfile.mkdtemp(prefix="nlsh-tests-")
atexit.register(shutil.rmtree, _TMP, True)
os.environ["NLSH_CACHE_DIR"] = os.path.join(_TMP, "cache")
if sys.platform == "win32":
    os.environ.setdefault("XDG_STATE_HOME", os.path.join(_TMP, "state"))
