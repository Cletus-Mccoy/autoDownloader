"""Entrypoint: file local audio files into the playlist folders by the sorter's model.

    python app/scripts/vibe_local_import.py            # dry run
    python app/scripts/vibe_local_import.py --execute  # move the files
"""

from vibe.local_import import main

if __name__ == "__main__":
    main()
