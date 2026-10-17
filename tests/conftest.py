import pytest
import sys
from pathlib import Path

# Make project root importable so tests can `import scrapers.calendar_picker_scraper`
ROOT = Path(__file__).parent.parent
sys.path.insert(0, str(ROOT))

FIXTURES_DIR = Path(__file__).parent / "fixtures"


@pytest.fixture(autouse=True)
def _reprise_sans_attente(monkeypatch):
    """Neutralise la temporisation de reprise pour TOUTE la suite.

    `fetch_panel_async` attend 2 s puis 4 s entre ses tentatives — c'est
    délibéré en production, où une reprise immédiate aggraverait la charge
    qui a causé le timeout. Mais un seul test qui déclenche un timeout
    sans injecter sa propre `pause` ajoute six secondes à la suite, et
    l'expérience de ce dépôt montre qu'une suite lente finit par ne plus
    être lancée.

    Les tests qui vérifient la CROISSANCE de la pause injectent leur
    propre `pause` et ne sont pas concernés.
    """
    from scrapers import booking_panel
    monkeypatch.setattr(booking_panel, "_PAUSE_REPRISE_BASE", 0)
