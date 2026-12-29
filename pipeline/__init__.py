"""CrowdWisdomTrading sentiment pipeline (Hong Kong).

Each stage is one module with a `run(cfg)` entry point. `run_all.py` calls them
in order. Every stage reads named files from data/ and writes named files back
to data/, so any stage can be re-run on its own.
"""

__version__ = "1.0.0"
