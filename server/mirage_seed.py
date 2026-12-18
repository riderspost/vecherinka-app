"""Puts the pictures found in cards/ into the deck table.

Cards in cards/test/ are placeholders drawn by a script: they are dealt right
away so the game can be tried. Anything else added to the table later starts
in 'review' and is dealt only once it has been approved.
"""

import os

from .db import BASE_DIR

CARDS_DIR = os.path.join(BASE_DIR, "cards")
IMAGE_EXT = (".svg", ".webp", ".png", ".jpg", ".jpeg")


def seed_mirage_cards(db):
    test_dir = os.path.join(CARDS_DIR, "test")
    if not os.path.isdir(test_dir):
        return
    for name in sorted(os.listdir(test_dir)):
        if name.lower().endswith(IMAGE_EXT):
            db.execute(
                "INSERT OR IGNORE INTO mirage_cards (file, status, source) VALUES (?, 'active', 'test')",
                (f"test/{name}",),
            )
    db.commit()
