import subprocess
import sys


def test_importing_the_rag_app_loads_no_model_stack():
    code = (
        "import sys, groundly_rag.app, groundly_rag.embedder; "
        "print(sorted(m for m in ('torch','docling','FlagEmbedding','transformers','mlx') "
        "if m in sys.modules))"
    )
    out = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, check=True)
    assert out.stdout.strip() == "[]"
