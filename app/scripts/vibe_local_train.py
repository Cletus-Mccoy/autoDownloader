"""Entrypoint: train the local-folder model (one folder = one class), in small batches.

    python app/scripts/vibe_local_train.py --dir /music --folders "House,Techno,DNB" --max-new 150
"""

from vibe.local_train import main

if __name__ == "__main__":
    main()
