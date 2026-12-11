"""Keep test and child-browser scratch files inside the workspace."""
import os
import tempfile
from pathlib import Path

scratch=Path(__file__).resolve().parents[1]/'.test-output'/'scratch'
scratch.mkdir(parents=True,exist_ok=True,mode=0o700)
os.environ['TMPDIR']=str(scratch)
tempfile.tempdir=str(scratch)
