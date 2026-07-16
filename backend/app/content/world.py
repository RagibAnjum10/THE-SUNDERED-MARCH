"""The Sundered March — structured world data (approved design).

Narrative prose lives in content/lore/*.md (RAG corpus). This module holds
the *mechanical* world: the location graph the executor validates moves
against, the bestiary, companions, and origin openings.
"""

LOCATIONS: dict[str, dict] = {
    "greyfallow": {
        "name": "Greyfallow",
        "connects": ["mirefen_road", "watchtower_verge", "ashvale_ruins", "cindermoor_approach"],
        "tags": ["town", "safe", "ledger", "remnant", "choir"],
    },
    "mirefen_road": {
        "name": "The Mirefen Road",
        "connects": ["greyfallow", "marlows_ford"],
        "tags": ["road", "ledger_patrols"],
    },
    "marlows_ford": {
        "name": "Marlow's Ford (burned)",
        "connects": ["mirefen_road"],
        "tags": ["ruin", "ledger_atrocity"],
    },
    "watchtower_verge": {
        "name": "Watchtower Verge",
        "connects": ["greyfallow", "the_cordon"],
        "tags": ["remnant", "fortified"],
    },
    "the_cordon": {
        "name": "The Cordon Line",
        "connects": ["watchtower_verge", "cindermoor_approach"],
        "tags": ["remnant", "dangerous"],
    },
    "ashvale_ruins": {
        "name": "Ashvale (riftwrack)",
        "connects": ["greyfallow", "cindermoor_approach"],
        "tags": ["riftwrack", "pale", "dangerous"],
    },
    "cindermoor_approach": {
        "name": "Cindermoor Approach",
        "connects": ["greyfallow", "ashvale_ruins", "the_cordon", "the_sunder"],
        "tags": ["riftwrack", "choir", "dangerous"],
    },
    "the_sunder": {
        "name": "The Sunder",
        "connects": ["cindermoor_approach"],
        "tags": ["rift", "endgame"],
    },
}

BESTIARY: dict[str, dict] = {
    "hollow_born": {
        "name": "Hollow-born", "hp": 11, "ac": 12, "damage": "1d6+1",
        "abilities": {"str": 12, "dex": 14, "con": 12, "int": 4, "wis": 8, "cha": 3},
        "challenge": "easy",
    },
    "hollow_husk": {
        "name": "Hollow Husk", "hp": 22, "ac": 13, "damage": "1d8+2",
        "abilities": {"str": 15, "dex": 10, "con": 14, "int": 3, "wis": 6, "cha": 3},
        "challenge": "medium",
    },
    "ledger_enforcer": {
        "name": "Ledger Enforcer", "hp": 16, "ac": 15, "damage": "1d8+1",
        "abilities": {"str": 13, "dex": 12, "con": 12, "int": 10, "wis": 10, "cha": 10},
        "challenge": "medium",
    },
    "choir_cantor": {
        "name": "Choir Cantor", "hp": 13, "ac": 11, "damage": "1d6",
        "abilities": {"str": 8, "dex": 10, "con": 10, "int": 13, "wis": 15, "cha": 14},
        "challenge": "medium",
    },
    "remnant_deserter": {
        "name": "Remnant Deserter", "hp": 12, "ac": 14, "damage": "1d6+1",
        "abilities": {"str": 12, "dex": 12, "con": 11, "int": 9, "wis": 9, "cha": 8},
        "challenge": "easy",
    },
    "pale_reaver": {
        "name": "Pale Reaver", "hp": 45, "ac": 15, "damage": "2d6+3",
        "abilities": {"str": 17, "dex": 13, "con": 16, "int": 7, "wis": 11, "cha": 8},
        "challenge": "deadly",
    },
}

COMPANIONS: dict[str, dict] = {
    "serrah_vane": {
        "name": "Serrah Vane",
        "personality": (
            "Ex-Ledger enforcer. Dry, economical, allergic to sentiment. Judges plans, "
            "not people. Values usefulness over forgiveness — especially her own."
        ),
        "secret": (
            "She countersigned the burning of Marlow's Ford. If the player uncovers the "
            "ledger page bearing her mark, she will not deny it."
        ),
        "location": "greyfallow",
        "stats": {"abilities": {"str": 14, "dex": 13, "con": 14, "int": 11, "wis": 12, "cha": 9},
                  "ac": 16, "damage": "1d8+2", "finesse": False},
        "hp": 24, "max_hp": 24,
    },
    "brother_cael": {
        "name": "Brother Cael",
        "personality": (
            "Defrocked Choir cantor. Gentle, guilt-ridden, precise about rift lore the way "
            "only a former believer can be. Flinches at hymns."
        ),
        "secret": (
            "He knows the Choir's method genuinely slows the Sunder — and exactly what it "
            "costs per year of calm. He has done the arithmetic and it keeps him up at night."
        ),
        "location": "greyfallow",
        "stats": {"abilities": {"str": 9, "dex": 10, "con": 11, "int": 14, "wis": 16, "cha": 13},
                  "ac": 13, "damage": "1d6", "finesse": False},
        "hp": 18, "max_hp": 18,
    },
    "wren": {
        "name": "Wren",
        "personality": (
            "Rift-touched scavenger. Sharp humor stretched over holes in her memory; she "
            "keeps lists of things she's afraid to forget. Loyal fast, spooked faster."
        ),
        "secret": (
            "Her missing memories are keys to why the Sunder opened. Recovering them "
            "changes her — and not gently."
        ),
        "location": "ashvale_ruins",
        "stats": {"abilities": {"str": 9, "dex": 16, "con": 12, "int": 12, "wis": 13, "cha": 12},
                  "ac": 14, "damage": "1d4+3", "finesse": True},
        "hp": 20, "max_hp": 20,
    },
}

ORIGIN_OPENINGS: dict[str, dict] = {
    "remnant_conscript": {
        "location": "watchtower_verge",
        "hook": (
            "Watchtower Verge, an hour before dawn. You are the last able soldier on the wall. "
            "A rider brings the first order from command in eight months: ABANDON THE TOWER, "
            "FALL BACK TO GREYFALLOW. The signature is General Osric's — and you buried "
            "Osric last winter. The Pale is moving in the treeline."
        ),
        "quest": {"slug": "the_last_order", "title": "The Last Order",
                  "description": ("Someone is issuing orders in a dead general's "
                                  "name. Reach Greyfallow; find out who.")},
    },
    "ledger_debtor": {
        "location": "mirefen_road",
        "hook": (
            "The Mirefen Road, dusk. Your collection job was simple: take the miller's plow-ox "
            "or take his thumbs. But the village on your docket is Marlow's Ford — and Marlow's "
            "Ford is a char-field with a single standing chimney. Your Ledger page says it paid "
            "in full, three days ago. Someone is riding up the road behind you."
        ),
        "quest": {"slug": "paid_in_full", "title": "Paid in Full",
                  "description": ("A burned village that settled its debt. A ledger "
                                  "that doesn't lie — supposedly. Find out what "
                                  "was collected.")},
    },
    "rift_touched": {
        "location": "ashvale_ruins",
        "hook": (
            "Ashvale, in the Pale-mist. You remember a fountain square, a baker named Edda, "
            "a bell with a crack in it. None of these exist anymore — the mist took them, and "
            "everyone else's memory of them. Only yours held. Behind you, the Choir's lanterns "
            "bob through the fog. They call your name like a hymn. They are not here to rescue you."
        ),
        "quest": {"slug": "the_rememberer", "title": "The Rememberer",
                  "description": ("You remember what the Pale erased. The Choir "
                                  "wants to harvest that. Escape Ashvale; learn "
                                  "why your memory held.")},
    },
}

MAIN_QUEST = {
    "slug": "the_widening",
    "title": "The Widening",
    "description": (
        "The Sunder is growing. The Ledger would starve it with order, the Choir would "
        "quiet it with offerings, the Remnant would seal it with a last stand. Every "
        "method works. Every method costs. Choose whose price gets paid."
    ),
}
