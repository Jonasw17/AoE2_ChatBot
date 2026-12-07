# -*- coding: utf-8 -*-
from rapidfuzz import fuzz, process, utils

from manager.data_manager import DataManager

# Community shorthand -> official in-game name. Targets are checked against the live
# data by tests/test_retriever.py, so a rename upstream shows up as a failing test.
UNIT_ALIASES = {
    'skirm': 'Skirmisher', 'skirms': 'Skirmisher',
    'imp skirm': 'Imperial Skirmisher', 'imp skirms': 'Imperial Skirmisher',
    'xbow': 'Crossbowman', 'xbows': 'Crossbowman',
    'arb': 'Arbalester', 'arbs': 'Arbalester', 'arba': 'Arbalester',
    'ca': 'Cavalry Archer', 'cav archer': 'Cavalry Archer', 'cav archers': 'Cavalry Archer',
    'hca': 'Heavy Cavalry Archer',
    'hc': 'Hand Cannoneer', 'hcs': 'Hand Cannoneer', 'hand cannon': 'Hand Cannoneer',
    'bbc': 'Bombard Cannon', 'bc': 'Bombard Cannon',
    'scout': 'Scout Cavalry', 'scouts': 'Scout Cavalry',
    'lc': 'Light Cavalry',
    'pala': 'Paladin', 'pally': 'Paladin', 'palas': 'Paladin',
    'cav': 'Cavalier',
    'spear': 'Spearman', 'spears': 'Spearman',
    'pike': 'Pikeman', 'pikes': 'Pikeman',
    'halb': 'Halberdier', 'halbs': 'Halberdier',
    'maa': 'Man-at-Arms', 'm@a': 'Man-at-Arms', 'men at arms': 'Man-at-Arms',
    'ls': 'Long Swordsman', 'longsword': 'Long Swordsman', 'longswords': 'Long Swordsman',
    '2h': 'Two-Handed Swordsman', '2hs': 'Two-Handed Swordsman',
    'two handed': 'Two-Handed Swordsman',
    'champ': 'Champion', 'champs': 'Champion',
    'mango': 'Mangonel', 'mangos': 'Mangonel',
    'treb': 'Trebuchet', 'trebs': 'Trebuchet',
    'scorp': 'Scorpion', 'scorps': 'Scorpion', 'heavy scorp': 'Heavy Scorpion',
    'ram': 'Battering Ram', 'rams': 'Battering Ram',
    'sram': 'Siege Ram', 'capped': 'Capped Ram',
    'sonager': 'Siege Onager', 'so': 'Siege Onager',
    'vil': 'Villager', 'vill': 'Villager', 'vils': 'Villager', 'vills': 'Villager',
    'villy': 'Villager', 'villies': 'Villager',
    'tk': 'Teutonic Knight', 'tks': 'Teutonic Knight',
    'ww': 'War Wagon',
    'camel': 'Camel Rider', 'camels': 'Camel Rider',
    'hcamel': 'Heavy Camel Rider', 'heavy camel': 'Heavy Camel Rider',
    'icr': 'Imperial Camel Rider', 'imp camel': 'Imperial Camel Rider',
    'cata': 'Cataphract', 'catas': 'Cataphract',
    'jan': 'Janissary', 'jani': 'Janissary', 'janis': 'Janissary',
    'conq': 'Conquistador', 'conqs': 'Conquistador',
    'demo': 'Demolition Ship', 'demos': 'Demolition Ship',
    'cg': 'Cannon Galleon',
    'fs': 'Fire Ship',
    'longbow': 'Longbowman', 'longbows': 'Longbowman',
    'cko': 'Chu Ko Nu', 'chu': 'Chu Ko Nu',
    'bele': 'Battle Elephant', 'battle ele': 'Battle Elephant',
    'war ele': 'War Elephant', 'ele archer': 'Elephant Archer',
    'steppe': 'Steppe Lancer', 'steppes': 'Steppe Lancer',
    'eagle': 'Eagle Warrior', 'eagles': 'Eagle Warrior',
    'ee': 'Elite Eagle Warrior',
    'geno': 'Genoese Crossbowman', 'genoese': 'Genoese Crossbowman',
    'organ': 'Organ Gun', 'organs': 'Organ Gun',
    'monks': 'Monk',
}

CIV_ALIASES = {
    'brits': 'Britons', 'briton': 'Britons',
    'byz': 'Byzantines', 'byzan': 'Byzantines', 'byzantine': 'Byzantines',
    'portu': 'Portuguese', 'porto': 'Portuguese', 'portus': 'Portuguese',
    'hindu': 'Hindustanis', 'hindus': 'Hindustanis',
    'viet': 'Vietnamese', 'viets': 'Vietnamese',
    'bohe': 'Bohemians', 'bohes': 'Bohemians', 'bohos': 'Bohemians',
    'burgs': 'Burgundians', 'burgundy': 'Burgundians',
    'lithu': 'Lithuanians', 'lithus': 'Lithuanians',
    'sicis': 'Sicilians',
    'teuts': 'Teutons',
    'saras': 'Saracens',
    'mayas': 'Mayans',
    'burm': 'Burmese',
    'ethi': 'Ethiopians', 'ethios': 'Ethiopians',
    'gurj': 'Gurjaras',
    'drav': 'Dravidians', 'dravs': 'Dravidians',
    'bengs': 'Bengalis',
    'georgs': 'Georgians',
    'armos': 'Armenians',
    'jurch': 'Jurchens',
    'varangs': 'Varangians',
}

BUILDING_ALIASES = {
    'tc': 'Town Center',
    'rax': 'Barracks',
    'range': 'Archery Range',
    'bs': 'Blacksmith', 'smith': 'Blacksmith',
    'uni': 'University',
    'ws': 'Siege Workshop', 'siege ws': 'Siege Workshop', 'workshop': 'Siege Workshop',
    'mc': 'Mining Camp',
    'tower': 'Watch Tower',
}

TECH_ALIASES = {
    'loom': 'Loom',
    'wheelbarrow': 'Wheelbarrow',
    'ha': 'Hand Cart', 'handcart': 'Hand Cart',
    'bl': 'Bloodlines',
    'conscript': 'Conscription',
    'ballistic': 'Ballistics',
}

# Upgrades that matter for a unit type, shown per civ by `?unit <unit> <civ>`.
# Names are checked against the civ trees by tests/test_retriever.py.
_ARCHER_ATTACK = ['Fletching', 'Bodkin Arrow', 'Bracer', 'Thumb Ring', 'Ballistics', 'Chemistry']
_ARCHER_ARMOR = ['Padded Archer Armor', 'Leather Archer Armor', 'Ring Archer Armor']
_MELEE_ATTACK = ['Forging', 'Iron Casting', 'Blast Furnace']
_CAV_ARMOR = ['Scale Barding Armor', 'Chain Barding Armor', 'Plate Barding Armor']
_INF_ARMOR = ['Scale Mail Armor', 'Chain Mail Armor', 'Plate Mail Armor']
UNIT_TYPE_TECHS = {
    'Archer': _ARCHER_ATTACK + _ARCHER_ARMOR + ['Conscription'],
    'Cavalry Archer': _ARCHER_ATTACK + _ARCHER_ARMOR + ['Parthian Tactics', 'Bloodlines',
                                                        'Husbandry', 'Conscription'],
    'Cavalry': _MELEE_ATTACK + _CAV_ARMOR + ['Bloodlines', 'Husbandry', 'Conscription'],
    'Camel': _MELEE_ATTACK + _CAV_ARMOR + ['Bloodlines', 'Husbandry', 'Conscription'],
    'Elephant': _MELEE_ATTACK + _CAV_ARMOR + ['Bloodlines', 'Husbandry', 'Conscription'],
    'Infantry': _MELEE_ATTACK + _INF_ARMOR + ['Squires', 'Arson', 'Conscription'],
    'Gunpowder': _ARCHER_ARMOR + ['Chemistry', 'Conscription'],
    'Siege': ['Siege Engineers', 'Chemistry'],
    'Monk': ['Redemption', 'Atonement', 'Sanctity', 'Fervor', 'Block Printing',
             'Illumination', 'Herbal Medicine', 'Theocracy'],
    'Ship': ['Careening', 'Dry Dock', 'Shipwright', 'Chemistry'],
}

# Queries shorter than this use plain ratio: WRatio would match them as a substring
# of almost any long name.
_SHORT_QUERY = 4


def _norm(text):
    return ' '.join(text.lower().split())


class DataRetriever:
    """Retrieve and query AoE2 data with proper formatting"""

    def __init__(self, fuzzy_threshold=80, data_dir='data', repo='SiegeEngineers/aoe2techtree',
                 branch='master', github_token=None, auto_load=True, data_manager=None):
        """Initialize the retriever"""
        self.data_manager = data_manager or DataManager(
            data_dir=data_dir, repo=repo, branch=branch,
            github_token=github_token, auto_load=auto_load,
        )
        self.fuzzy_threshold = fuzzy_threshold

    # ------------------------------------------------------------------
    # Name matching
    # ------------------------------------------------------------------

    def _match(self, query, choices, aliases):
        """Exact name -> alias -> 'elite <alias>' -> fuzzy match. Returns a name or None."""
        q = _norm(query or '')
        if not q or not choices:
            return None

        by_lower = {c.lower(): c for c in choices}
        if q in by_lower:
            return by_lower[q]

        target = aliases.get(q)
        if target and target.lower() in by_lower:
            return by_lower[target.lower()]

        # 'elite skirms', 'e skirm', 'e. cata'
        for prefix in ('elite ', 'e. ', 'e '):
            if q.startswith(prefix):
                rest = q[len(prefix):]
                base = aliases.get(rest, rest).lower()
                for candidate in (f'elite {base}', f'e. {base}'):
                    if candidate in by_lower:
                        return by_lower[candidate]

        scorer = fuzz.ratio if len(q) < _SHORT_QUERY else fuzz.WRatio
        match = process.extractOne(q, choices, scorer=scorer, processor=utils.default_process,
                                   score_cutoff=self.fuzzy_threshold)
        return match[0] if match else None

    def fuzzy_match_civ(self, civ_name):
        """Find closest matching civilization name"""
        return self._match(civ_name, self.data_manager.get_civ_names(), CIV_ALIASES)

    def fuzzy_match_unit(self, unit_name):
        """Find closest matching unit name"""
        return self._match(unit_name, self.data_manager.get_unit_names(), UNIT_ALIASES)

    def fuzzy_match_tech(self, tech_name):
        """Find closest matching technology name"""
        return self._match(tech_name, self.data_manager.get_tech_names(), TECH_ALIASES)

    def fuzzy_match_building(self, building_name):
        """Find closest matching building name"""
        return self._match(building_name, self.data_manager.get_building_names(),
                           BUILDING_ALIASES)

    def _strict_civ(self, text):
        """Civ for a query suffix like 'brits' / 'britons' / 'brit'. Stricter than
        fuzzy_match_civ so that '?unit teutonic knight' isn't read as a civ."""
        q = _norm(text)
        civs = self.data_manager.get_civ_names()
        by_lower = {c.lower(): c for c in civs}
        if q in by_lower:
            return by_lower[q]
        if CIV_ALIASES.get(q, '').lower() in by_lower:
            return by_lower[CIV_ALIASES[q].lower()]
        if len(q) >= 4:
            prefixed = [c for c in civs if c.lower().startswith(q)]
            if len(prefixed) == 1:
                return prefixed[0]
        match = process.extractOne(q, civs, scorer=fuzz.ratio, processor=utils.default_process,
                                   score_cutoff=88)
        return match[0] if match else None

    def split_unit_and_civ(self, text):
        """'arbalester britons' -> ('arbalester', 'Britons'); 'knight' -> ('knight', None)"""
        q = _norm(text or '')
        if q in {name.lower() for name in self.get_all_units()}:
            return text, None
        words = q.split()
        for size in (1, 2):
            if len(words) > size:
                civ = self._strict_civ(' '.join(words[-size:]))
                unit_part = ' '.join(words[:-size])
                if civ and self.fuzzy_match_unit(unit_part):
                    return unit_part, civ
        return text, None

    @staticmethod
    def suggest(choices, current, limit=25):
        """Names for slash-command autocomplete: prefix matches, then substring matches.
        Falls back to fuzzy matches only when nothing contains the text (typos)."""
        q = _norm(current or '')
        if not q:
            return list(choices[:limit])
        starts = [c for c in choices if c.lower().startswith(q)]
        contains = [c for c in choices if q in c.lower() and c not in starts]
        result = starts + contains
        if not result:
            fuzzy = process.extract(q, choices, scorer=fuzz.WRatio,
                                    processor=utils.default_process, limit=limit,
                                    score_cutoff=70)
            result = [name for name, _, _ in fuzzy]
        return result[:limit]

    def suggest_civs(self, current):
        return self.suggest(self.get_all_civs(), current)

    def suggest_units(self, current):
        unit_part, civ = self.split_unit_and_civ(current)
        if civ:
            return [f"{unit} {civ}" for unit in self.suggest(self.get_all_units(), unit_part)]
        return self.suggest(self.get_all_units(), current)

    def suggest_techs(self, current):
        return self.suggest(self.get_all_techs(), current)

    def suggest_buildings(self, current):
        return self.suggest(self.get_all_buildings(), current)

    # ------------------------------------------------------------------
    # Lookups
    # ------------------------------------------------------------------

    def get_civ_info(self, civ_name):
        """Get complete civilization information"""
        matched_name = self.fuzzy_match_civ(civ_name)
        if not matched_name:
            return None

        civ_data = self.data_manager.get_civ_data(matched_name)
        if not civ_data:
            return None

        tech_tree = self.data_manager.load_civ_tree(matched_name)

        result = {
            'name': matched_name,
            'data': civ_data,
            'tech_tree': tech_tree
        }

        parsed = self.data_manager.get_civ_parsed_info(matched_name)
        if parsed:
            result['civ_type'] = parsed.get('civ_type', '')
            result['bonuses'] = parsed.get('bonuses', [])
            result['unique_units'] = parsed.get('unique_units', [])
            result['unique_techs'] = parsed.get('unique_techs', [])
            result['team_bonus'] = parsed.get('team_bonus', '')
        else:
            result['bonuses'] = []
            result['unique_units'] = []
            result['unique_techs'] = []
            result['team_bonus'] = ''

        return result

    def get_unit_info(self, unit_name):
        """Get unit information with parsed armor and attacks"""
        matched_name = self.fuzzy_match_unit(unit_name)
        if not matched_name:
            return None
        return self.data_manager.get_unit_data(matched_name)

    def get_unit_report(self, query):
        """Unit info plus tech tree context: where it's trained, its upgrade line, which civs
        get it, and, for '?unit <unit> <civ>', that civ's version."""
        unit_query, civ = self.split_unit_and_civ(query)
        unit = self.get_unit_info(unit_query)
        if not unit:
            return None
        dm = self.data_manager
        unit_id = unit['Unit_Id']
        availability = dm.get_unit_availability(unit_id)
        unit['Availability'] = availability
        unit['Production'] = dm.get_unit_production(unit_id, civ)
        unit['Upgrade_Line'] = dm.get_upgrade_line(unit_id, civ)
        if civ:
            classification = unit.get('Counter_Info', {}).get('classification', '')
            techs = dm.get_civ_tech_status(civ, UNIT_TYPE_TECHS.get(classification, []))
            parsed = dm.get_civ_parsed_info(civ) or {}
            unit['Civ'] = {
                'name': civ,
                'civ_type': parsed.get('civ_type', ''),
                'available': bool(availability) and civ in availability['available'],
                'techs': {name: ok for name, ok in techs.items() if ok is not None},
            }
        return unit

    def get_counter_report(self, query):
        """Unit info plus the units that deal bonus damage to it."""
        unit_query, _ = self.split_unit_and_civ(query)
        unit = self.get_unit_info(unit_query)
        if not unit:
            return None
        unit['Bonus_Damage_From'] = self.data_manager.get_bonus_damage_sources(unit['name'])
        unit['Availability'] = self.data_manager.get_unit_availability(unit['Unit_Id'])
        return unit

    def get_tech_info(self, tech_name):
        """Get technology information by name"""
        matched_name = self.fuzzy_match_tech(tech_name)
        if not matched_name:
            return None
        return self.data_manager.get_tech_data(matched_name)

    def get_building_info(self, building_name):
        """Get building information by name"""
        matched_name = self.fuzzy_match_building(building_name)
        if not matched_name:
            return None
        return self.data_manager.get_building_data(matched_name)

    def compare_civs(self, civ1_name, civ2_name):
        """Compare two civilizations"""
        civ1_data = self.get_civ_info(civ1_name)
        civ2_data = self.get_civ_info(civ2_name)

        if not civ1_data or not civ2_data:
            return None

        return {
            'civ1': civ1_data,
            'civ2': civ2_data
        }

    def get_civ_bonuses(self, civ_name):
        """Get civilization bonuses"""
        civ_data = self.get_civ_info(civ_name)
        if not civ_data:
            return None

        return {
            'civilization': civ_data['name'],
            'bonuses': civ_data.get('bonuses', []),
            'team_bonus': civ_data.get('team_bonus', ''),
            'unique_units': civ_data.get('unique_units', []),
            'unique_techs': civ_data.get('unique_techs', [])
        }

    def get_all_civs(self):
        """Get list of all civilizations"""
        return self.data_manager.get_civ_names()

    def get_all_units(self):
        """Get list of all units"""
        return self.data_manager.get_unit_names()

    def get_all_techs(self):
        """Get list of all technologies"""
        return self.data_manager.get_tech_names()

    def get_all_buildings(self):
        """Get list of all buildings"""
        return self.data_manager.get_building_names()

    def search_units(self, query):
        """Search units by partial name match"""
        return self.data_manager.search_units(query)

    def search_buildings(self, query):
        """Search buildings by partial name match"""
        return self.data_manager.search_buildings(query)

    # ------------------------------------------------------------------
    # Updates (blocking: call from a worker thread in async code)
    # ------------------------------------------------------------------

    def check_for_updates(self):
        """(update_available, remote_version). Raises requests.RequestException."""
        return self.data_manager.check_for_updates()

    def refresh_data(self, force=False):
        """Download new data if upstream changed. Returns an UpdateResult."""
        return self.data_manager.refresh(force=force)

    def force_data_update(self):
        """Force a fresh download from GitHub"""
        return self.data_manager.refresh(force=True)

    def get_data_info(self):
        """Get information about loaded data"""
        return self.data_manager.get_data_info()


if __name__ == '__main__':
    retriever = DataRetriever()
    for query in ('briton', 'knght', 'skirms', 'e skirm', 'hca', 'brits', 'tc'):
        print(query, '->', retriever.fuzzy_match_unit(query) or retriever.fuzzy_match_civ(query)
              or retriever.fuzzy_match_building(query))
