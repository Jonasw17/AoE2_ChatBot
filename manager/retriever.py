# -*- coding: utf-8 -*-
import re

from rapidfuzz import fuzz, process, utils

from manager.data_manager import DataManager
from manager.gameplan import GamePlanner
from manager.maps import MAP_LADDERS, MapPicker
from manager.insights import UNIT_TYPE_TECHS, Insights  # noqa: F401 (UNIT_TYPE_TECHS re-exported)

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
        self.insights = Insights(self.data_manager)
        self.planner = GamePlanner(self.data_manager, self.insights)
        self.map_picker = MapPicker(self.data_manager, self.planner)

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

    def unit_match_score(self, query):
        """(unit name, 0-100 confidence) for a unit query; (None, 0) if nothing matches."""
        name = self.fuzzy_match_unit(query)
        if not name:
            return None, 0
        q = _norm(query)
        if q == name.lower() or UNIT_ALIASES.get(q, '').lower() == name.lower():
            return name, 100
        score = fuzz.WRatio(q, name.lower()) if len(q) >= _SHORT_QUERY else fuzz.ratio(q, name.lower())
        if q.startswith(('elite ', 'e ', 'e. ')) and name.lower().startswith('elite'):
            score = max(score, 95)
        return name, score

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

    def suggest_maps(self, current):
        return self.suggest(self.map_picker.known_maps(), current)

    def suggest_map_query(self, current):
        """?map suggestions: map names, and once a known map is typed, 'team' and civs after it."""
        head, _, last = (current or '').rpartition(' ')
        if head and last.lower() in MAP_LADDERS:
            return [current]
        words = head.split()
        base = ' '.join(words[:-1]) if words and words[-1].lower() in MAP_LADDERS else head
        if base and base.lower() in {m.lower() for m in self.map_picker.known_maps()}:
            ladder = [f"{head} team"] if base == head and 'team'.startswith(last.lower()) else []
            return ladder + [f"{head} {civ}" for civ in self.suggest_civs(last)]
        return self.suggest_maps(current)

    def split_map_and_civ(self, text, extra_names=()):
        """'arabia franks' or 'franks arabia' -> ('Arabia', 'Franks'); 'arabia' -> ('Arabia', None).
        The map is None when it isn't known."""
        words = (text or '').split()
        if len(words) > 1:
            for civ_words, map_words in ((words[-1:], words[:-1]), (words[:1], words[1:])):
                civ = self._strict_civ(' '.join(civ_words))
                matched = civ and self.match_map(' '.join(map_words), extra_names)
                if matched:
                    return matched, civ
        return self.match_map(text, extra_names), None

    def match_map(self, name, extra_names=()):
        """Closest map name among the known map profiles and extra names, or None."""
        choices = list(dict.fromkeys(self.map_picker.known_maps() + list(extra_names)))
        return self._match(name, choices, {})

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

        result['fully_upgraded'] = self.insights.fully_upgraded(matched_name)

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
        """Unit info plus the units that deal bonus damage to it. With a civ
        ('?counter knight britons'), also which of those counters that civ can build."""
        unit_query, civ = self.split_unit_and_civ(query)
        unit = self.get_unit_info(unit_query)
        if not unit:
            return None
        unit['Bonus_Damage_From'] = self.data_manager.get_bonus_damage_sources(unit['name'])
        unit['Availability'] = self.data_manager.get_unit_availability(unit['Unit_Id'])
        if civ:
            parsed = self.data_manager.get_civ_parsed_info(civ) or {}
            unit['Civ'] = {'name': civ, 'civ_type': parsed.get('civ_type', '')}
            unit['Civ_Counters'] = self.insights.civ_counters(unit['name'], civ)
        return unit

    _VS_SEPARATOR = re.compile(r'\s+(?:vs\.?|versus|against|v)\s+|\s*[,/|]\s*', re.IGNORECASE)

    def _unit_side(self, text):
        """'paladin franks' -> (unit name, civ or None, score)"""
        unit_part, civ = self.split_unit_and_civ(text)
        name, score = self.unit_match_score(unit_part)
        return name, civ, score

    def parse_vs(self, text):
        """'knight halberdier', 'paladin franks vs halberdier britons', 'hca, skirms'
        -> ((unit, civ), (unit, civ)) or None."""
        text = _norm(text or '')
        parts = [p for p in self._VS_SEPARATOR.split(text) if p.strip()]
        if len(parts) == 2:
            left, right = self._unit_side(parts[0]), self._unit_side(parts[1])
            if left[0] and right[0]:
                return (left[0], left[1]), (right[0], right[1])
            return None
        words = text.split()
        best, best_key = None, None
        for i in range(1, len(words)):
            left = self._unit_side(' '.join(words[:i]))
            right = self._unit_side(' '.join(words[i:]))
            if not (left[0] and right[0]):
                continue
            key = (min(left[2], right[2]), left[2] + right[2])
            if best_key is None or key > best_key:
                best, best_key = ((left[0], left[1]), (right[0], right[1])), key
        return best

    def get_vs_report(self, text):
        """Two units' combat stats (with civ upgrades if civs were given) and the duel."""
        parsed = self.parse_vs(text)
        if not parsed:
            return None
        (name_a, civ_a), (name_b, civ_b) = parsed
        unit_a, unit_b = self.data_manager.get_unit_data(name_a), self.data_manager.get_unit_data(name_b)
        a = self.insights.combat_stats(unit_a, civ_a)
        b = self.insights.combat_stats(unit_b, civ_b)
        return {'a': a, 'b': b, 'duel': self.insights.duel(a, b)}

    def get_matchup(self, civ1_name, civ2_name, map_profile=None):
        """A game plan for civ1 against civ2 (on a map profile when given), plus what each civ
        has over the other."""
        civ1, civ2 = self.get_civ_info(civ1_name), self.get_civ_info(civ2_name)
        if not civ1 or not civ2:
            return None
        report = self.insights.matchup(civ1['name'], civ2['name'])
        for key, civ in (('civ1_unique', civ1), ('civ2_unique', civ2)):
            units = []
            for unit_name in self._unique_unit_names(civ):
                unit = self.get_unit_info(unit_name)
                if unit:
                    units.append({'name': unit['name'],
                                  'weak_vs': unit.get('Description_Info', {}).get('weak_vs', [])})
            report[key] = units
        report['civ1'], report['civ2'] = civ1, civ2
        report['plan'] = self.planner.plan(civ1['name'], civ2['name'], map_profile)
        return report

    @staticmethod
    def _unique_unit_names(civ):
        names = []
        for entry in civ.get('unique_units', []):
            found = re.findall(r'([^,(]+?)\s*\(([^)]*)\)', entry)
            names += [name.strip() for name, _ in found] or [entry.strip()]
        return names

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
