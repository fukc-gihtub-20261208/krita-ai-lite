"""Generative AI plugin for Krita"""

__version__ = "1.54.0"

import importlib.util

if not importlib.util.find_spec(".websockets.src", "ai_diffusion"):
    raise ImportError(
        "Could not find websockets module. This indicates that it was not installed with the"
        " plugin. If building from source, run 'git submodule update --init' first; otherwise"
        " make sure to install the complete packaged plugin, not just the source tree."
    )

# The following imports depend on the code running inside Krita
if importlib.util.find_spec("krita"):
    import krita

    if not getattr(krita, "IS_MOCK", False):
        krita_ver = krita.Krita.instance().version()
        if not krita_ver.startswith("6"):
            raise ImportError(f"This Plugin is for Krita 6.x, but you are using Krita {krita_ver}.")

        from .extension import AIToolsExtension as AIToolsExtension

# When not running inside Krita, try to import the development placeholder for Krita functions
else:
    import sys
    from pathlib import Path

    mock_dir = Path(__file__).parent.parent / "tests" / "mock"
    if mock_dir.exists():
        sys.path.append(str(mock_dir))
