"""Dégradation du self-transfer builder quand aucun hub n'est configuré."""

import scrapers.self_transfer_builder as self_transfer_builder
from scrapers.self_transfer_builder import run_self_transfer_builder


def test_run_self_transfer_builder_skips_when_no_hubs_configured(monkeypatch, capsys):
    """`SELF_TRANSFER_HUBS = None` (Phase 0 pas encore câblée, cf. Task 11) ne
    doit pas planter `run_self_transfer_builder` avec un `TypeError` sur
    `len(None)` : aucune dégradation silencieuse, mais pas de crash non plus
    — le hub manquant est une cause nommée, pas une exception qui remonte.

    Import statique dans `self_transfer_builder.py` (`from config import
    SELF_TRANSFER_HUBS`) : le nom est lié au chargement du module, donc
    patcher `config.SELF_TRANSFER_HUBS` serait sans effet ici. On patche le
    nom local du module, le seul que la fonction lit réellement.
    """
    monkeypatch.setattr(self_transfer_builder, "SELF_TRANSFER_HUBS", None)

    from tests.test_search_request import requete_aller_retour

    assert run_self_transfer_builder([], requete_aller_retour()) == []
    assert "⚠️" in capsys.readouterr().out
