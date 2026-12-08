# -*- coding: utf-8 -*-
"""
AoE2 data manager.

Data comes from the aoe2techtree repository (github.com/SiegeEngineers/aoe2techtree),
which the community updates after every AoE2 DE patch.

How updates work:
  * The cache in ``<data_dir>/current/`` is one snapshot of upstream's ``data/`` folder,
    pinned to a single commit. ``version.json`` records that commit's SHA.
  * ``check_for_updates()`` makes ONE GitHub API call and compares the latest commit SHA
    touching ``data/`` with the cached SHA. No timestamps, so no timezone issues.
  * ``refresh()`` downloads data.json, strings.json and every civ tree from that exact
    commit into a staging folder, validates it, and only then swaps it in. A failed or
    broken download never replaces working data.
  * Lookups only read the in-memory snapshot; they never touch the network.
"""
import html as html_lib
import json
import logging
import os
import re
import shutil
import threading
from collections import Counter, defaultdict
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path

import requests

log = logging.getLogger(__name__)

EMPTY_DESCRIPTION = {'description': '', 'strong_vs': [], 'weak_vs': [], 'effect': ''}
AGE_NAMES = {1: 'Dark Age', 2: 'Feudal Age', 3: 'Castle Age', 4: 'Imperial Age'}
# link_node_type values in the trees that mean "upgrades from this unit"
UNIT_LINK_TYPES = {'Unit', 'UnitUpgrade', 'UniqueUnit', 'RegionalUnit'}


def _is_available(tree_item):
    return bool(tree_item) and tree_item.get('node_status') != 'NotAvailable'


def _clean_tree_name(name):
    return ' '.join(re.sub(r'<br\s*/?>', ' ', name or '').split())


class DataValidationError(ValueError):
    """Downloaded or cached data does not have the expected shape."""


def _normalize_key(name):
    """'Britons' / 'BRITONS.json' stem / 'britons' -> 'britons'"""
    return re.sub(r'[^a-z0-9]', '', name.lower())


def _patch_label(message):
    """'Implement DE Update 188329' -> 'Update 188329'; '' if the commit isn't a patch."""
    m = re.search(r'update\s+(\d{5,})', message or '', flags=re.IGNORECASE)
    return f"Update {m.group(1)}" if m else ''


def _patch_notes_url(message):
    """Upstream puts the official patch notes link in the commit body."""
    m = re.search(r'https?://(?:www\.)?ageofempires\.com/\S+', message or '')
    return m.group(0).rstrip(').,') if m else ''


@dataclass
class DataSnapshot:
    """One consistent set of game data. Replaced as a whole on refresh."""
    main: dict = field(default_factory=dict)
    strings: dict = field(default_factory=dict)
    trees: dict = field(default_factory=dict)
    version: dict = field(default_factory=dict)
    data: dict = field(default_factory=dict)
    # section ('Unit'/'Tech'/'Building') -> {lower display name: (display name, id)}
    indexes: dict = field(default_factory=dict)
    # section -> sorted unique display names
    names: dict = field(default_factory=dict)
    # section -> {id: display name} (every id, including duplicates of a name)
    id_names: dict = field(default_factory=dict)
    # unit id -> {civ: tree item}
    tree_units: dict = field(default_factory=dict)
    # civ -> {tech name (lower): tree item}
    tree_techs: dict = field(default_factory=dict)
    # unit id -> [unit ids that upgrade from it]
    unit_children: dict = field(default_factory=dict)
    # derived values computed on first use (line roots, fully upgraded lines, ...)
    cache: dict = field(default_factory=dict)

    @property
    def is_empty(self):
        return not self.main


@dataclass
class UpdateResult:
    """Outcome of DataManager.refresh()."""
    downloaded: bool                 # a new snapshot was downloaded and swapped in
    changed: bool                    # upstream commit differs from what we had
    version: dict
    previous_version: dict = field(default_factory=dict)
    new_civs: list = field(default_factory=list)
    removed_civs: list = field(default_factory=list)
    counts: dict = field(default_factory=dict)
    previous_counts: dict = field(default_factory=dict)


class DataManager:
    """Manage AoE2 data from GitHub JSON files with proper armor class handling"""

    # Armor/attack class IDs as used in the game data (verified against the units that
    # carry them, e.g. Monks have class 25, Trebuchets 17 + 20, Eagle Warriors 29).
    ARMOR_CLASSES = {
        0: "Wonders",
        1: "Infantry",
        2: "Turtle Ships",
        3: "Base Pierce",
        4: "Base Melee",
        5: "War Elephants",
        8: "Cavalry",
        11: "All Buildings",
        13: "Stone Defense",
        14: "Predator Animals",
        15: "Archers",
        16: "Ships",
        17: "Rams & Trebuchets",
        18: "Trees",
        19: "Unique Units",
        20: "Siege Weapons",
        21: "Standard Buildings",
        22: "Walls & Gates",
        23: "Gunpowder Units",
        24: "Boars",
        25: "Monks",
        26: "Castles",
        27: "Spearmen",
        28: "Cavalry Archers",
        29: "Eagle Warriors",
        30: "Camels",
        31: "Obsolete",
        32: "Condottieri",
        33: "Unused",
        34: "Fishing Ships",
        35: "Mamelukes",
        36: "Heroes & Kings",
        37: "Hussite Wagons",
        38: "Crossbows & Slingers",
        39: "Mounted Units",
        40: "Houses & Walls",
        41: "Fire Ships",
        60: "Warships",
    }

    # Classes that are never worth showing as an armor or bonus line.
    # 3/4 are the base pierce/melee values, 31 is on every unit with 0, 33 is unused.
    HIDDEN_CLASSES = {3, 4, 31, 33}

    # Unit type classifications - used only for the display label ("Cavalry Unit" etc.)
    # Counter data (strong_against / countered_by) is intentionally NOT stored here
    # because it is too coarse: Scout-line counters Monks while Knight-line is weak to
    # Monks, but both are classified as "Cavalry". The game's own description strings
    # (parsed by parse_description_string) are the authoritative source for counter info.
    # First matching armor class decides the unit type label (order matters: an Elephant
    # Archer has both 28 and 5, a Bombard Cannon both 20 and 23).
    CLASSIFICATION_BY_ARMOR = [
        (25, 'Monk'), (16, 'Ship'), (20, 'Siege'), (17, 'Siege'), (28, 'Cavalry Archer'),
        (5, 'Elephant'), (30, 'Camel'), (8, 'Cavalry'), (23, 'Gunpowder'), (15, 'Archer'),
        (1, 'Infantry'),
    ]

    UNIT_CLASSIFICATIONS = {
        'Infantry':       {},
        'Archer':         {},
        'Cavalry':        {},
        'Cavalry Archer': {},
        'Siege':          {},
        'Monk':           {},
    }

    # strings.json keys relative to an entry's LanguageNameId. Checked against the
    # name_string_id / help_string_id values in the civ trees by the tests.
    NAME_STRING_OFFSETS = {'Unit': 9000, 'Building': 9000, 'Tech': 10000}
    HELP_STRING_OFFSET = 21000
    SECTIONS = ('Unit', 'Tech', 'Building')

    API_ROOT = "https://api.github.com"
    RAW_ROOT = "https://raw.githubusercontent.com"
    TREE_DOWNLOAD_WORKERS = 8

    def __init__(self, data_dir="data", repo="SiegeEngineers/aoe2techtree", branch="master",
                 github_token=None, auto_load=True):
        """Initialize the data manager.

        auto_load: load the cached snapshot from disk, downloading it if there is none.
        Pass False to defer that to ensure_loaded() (the bot does this in a worker thread).
        """
        self.data_dir = Path(data_dir)
        self.data_dir.mkdir(parents=True, exist_ok=True)
        self.repo = repo
        self.branch = branch
        self.github_token = github_token

        self.session = requests.Session()
        self.session.headers['User-Agent'] = 'aoe2-discord-bot'

        self._snapshot = DataSnapshot()
        self._refresh_lock = threading.Lock()
        self.unknown_armor_classes = set()
        self.last_checked = None        # UTC datetime of the last successful update check
        self.last_check_error = None    # message of the last failed check, if any

        if auto_load:
            self.ensure_loaded()

    # ------------------------------------------------------------------
    # Paths
    # ------------------------------------------------------------------

    @property
    def current_dir(self):
        return self.data_dir / 'current'

    @property
    def staging_dir(self):
        return self.data_dir / '.staging'

    @property
    def old_dir(self):
        return self.data_dir / '.old'

    # ------------------------------------------------------------------
    # Snapshot access
    # ------------------------------------------------------------------

    @property
    def data(self):
        """{'main': data.json, 'strings': strings.json} of the current snapshot."""
        return self._snapshot.data

    @property
    def version(self):
        return self._snapshot.version

    @property
    def civ_trees(self):
        return self._snapshot.trees

    def is_loaded(self):
        return not self._snapshot.is_empty

    def ensure_loaded(self):
        """Load the snapshot from disk; download one if the cache is missing or broken."""
        if self.is_loaded():
            return
        try:
            self._snapshot = self._read_snapshot(self.current_dir)
            log.info("Loaded cached AoE2 data (%s)", self.version.get('sha', 'unknown')[:7])
            return
        except FileNotFoundError:
            log.info("No cached AoE2 data found, downloading...")
        except (ValueError, OSError) as e:
            log.warning("Cached AoE2 data is unusable (%s), downloading again...", e)
        self.refresh(force=True)

    # ------------------------------------------------------------------
    # HTTP
    # ------------------------------------------------------------------

    def _api_get(self, path, params=None):
        headers = {'Accept': 'application/vnd.github+json'}
        if self.github_token:
            headers['Authorization'] = f"Bearer {self.github_token}"
        response = self.session.get(f"{self.API_ROOT}{path}", params=params,
                                    headers=headers, timeout=15)
        response.raise_for_status()
        return response.json()

    def _raw_get(self, ref, path):
        """Download a file from the repo at a given commit SHA (or branch) as bytes."""
        response = self.session.get(f"{self.RAW_ROOT}/{self.repo}/{ref}/{path}", timeout=30)
        response.raise_for_status()
        return response.content

    # ------------------------------------------------------------------
    # Update checking
    # ------------------------------------------------------------------

    def get_remote_version(self):
        """Latest upstream commit that touched data/, plus the most recent game patch
        among the last few commits. One GitHub API request.

        Raises requests.RequestException if GitHub can't be reached.
        """
        commits = self._api_get(f"/repos/{self.repo}/commits",
                                params={'path': 'data', 'sha': self.branch, 'per_page': 10})
        if not commits:
            raise requests.RequestException("GitHub returned no commits for data/")
        latest = commits[0]
        version = {
            'sha': latest['sha'],
            'date': latest['commit']['committer']['date'],
            'message': latest['commit']['message'].splitlines()[0],
            'patch': '',
            'patch_notes_url': '',
            'patch_date': '',
        }
        for commit in commits:
            message = commit['commit']['message']
            label, url = _patch_label(message), _patch_notes_url(message)
            if label or url:
                version.update(patch=label or message.splitlines()[0], patch_notes_url=url,
                               patch_date=commit['commit']['committer']['date'])
                break
        return version

    def check_for_updates(self):
        """Return (update_available, remote_version).

        Raises requests.RequestException if GitHub can't be reached.
        """
        try:
            remote = self.get_remote_version()
        except requests.RequestException as e:
            self.last_check_error = str(e)
            raise
        self.last_checked = datetime.now(timezone.utc)
        self.last_check_error = None
        return remote['sha'] != self.version.get('sha'), remote

    def refresh(self, force=False):
        """Download the latest data if upstream changed (or always, with force=True).

        Returns an UpdateResult. Raises on network or validation failure; the
        current data stays in place in that case.
        """
        with self._refresh_lock:
            try:
                update_available, remote = self.check_for_updates()
            except requests.RequestException:
                if not force:
                    raise
                # Can't reach the API: fall back to the branch head, version unknown.
                update_available, remote = True, None

            old = self._snapshot
            if not force and not update_available:
                return UpdateResult(downloaded=False, changed=False, version=old.version,
                                    counts=self._counts(old))

            ref = remote['sha'] if remote else self.branch
            log.info("Downloading AoE2 data at %s...", ref[:7])
            self._download_to_staging(ref, remote)
            try:
                new = self._read_snapshot(self.staging_dir)
            except Exception:
                shutil.rmtree(self.staging_dir, ignore_errors=True)
                raise
            self._swap_staging_into_place()
            self._snapshot = new
            self._cleanup_legacy_files()

            old_civs, new_civs = set(old.main.get('civs', {})), set(new.main.get('civs', {}))
            changed = old.version.get('sha') != new.version.get('sha') or old.is_empty
            log.info("AoE2 data ready: %s (%s)", new.version.get('patch') or 'unknown version',
                     new.version.get('sha', 'unknown')[:7])
            return UpdateResult(
                downloaded=True,
                changed=changed,
                version=new.version,
                previous_version=old.version,
                new_civs=sorted(new_civs - old_civs) if not old.is_empty else [],
                removed_civs=sorted(old_civs - new_civs),
                counts=self._counts(new),
                previous_counts=self._counts(old),
            )

    # ------------------------------------------------------------------
    # Download / validate / swap
    # ------------------------------------------------------------------

    def _download_to_staging(self, ref, remote):
        staging = self.staging_dir
        shutil.rmtree(staging, ignore_errors=True)
        (staging / 'trees').mkdir(parents=True)
        try:
            (staging / 'data.json').write_bytes(self._raw_get(ref, 'data/data.json'))
            (staging / 'strings.json').write_bytes(
                self._raw_get(ref, 'data/locales/en/strings.json'))

            main = json.loads((staging / 'data.json').read_text(encoding='utf-8'))
            tree_files = self._list_tree_files(ref, main.get('civs', {}))

            def fetch(filename):
                (staging / 'trees' / filename).write_bytes(
                    self._raw_get(ref, f'data/trees/{filename}'))

            with ThreadPoolExecutor(max_workers=self.TREE_DOWNLOAD_WORKERS) as pool:
                for future in [pool.submit(fetch, name) for name in tree_files]:
                    future.result()

            version = dict(remote or {'sha': ref, 'date': '', 'message': '', 'patch': '',
                                      'patch_notes_url': '', 'patch_date': ''})
            version['downloaded_at'] = datetime.now(timezone.utc).isoformat(timespec='seconds')
            (staging / 'version.json').write_text(json.dumps(version, indent=2), encoding='utf-8')
        except Exception:
            shutil.rmtree(staging, ignore_errors=True)
            raise

    def _list_tree_files(self, ref, civs):
        """File names in data/trees/. Uses one API call, falls back to guessing names."""
        try:
            listing = self._api_get(f"/repos/{self.repo}/contents/data/trees",
                                    params={'ref': ref})
            return [item['name'] for item in listing
                    if item.get('type') == 'file' and item['name'].endswith('.json')]
        except requests.RequestException as e:
            log.warning("Could not list civ trees (%s), guessing file names", e)
            return [f"{civ.upper().replace(' ', '_')}.json" for civ in civs]

    @staticmethod
    def _validate(main, strings):
        problems = []
        if not isinstance(main, dict):
            raise DataValidationError("data.json is not a JSON object")
        if not isinstance(main.get('civs'), dict) or not main['civs']:
            problems.append("data.json has no civs")
        data_section = main.get('data')
        if not isinstance(data_section, dict):
            problems.append("data.json has no 'data' section")
        else:
            for key in ('Unit', 'Tech', 'Building'):
                if not isinstance(data_section.get(key), dict) or not data_section[key]:
                    problems.append(f"data.json has no {key} entries")
        if not isinstance(strings, dict) or len(strings) < 100:
            problems.append("strings.json is missing or nearly empty")
        if problems:
            raise DataValidationError("; ".join(problems))

    def _read_snapshot(self, directory):
        """Read and validate a snapshot folder. Raises FileNotFoundError / ValueError."""
        directory = Path(directory)
        main = json.loads((directory / 'data.json').read_text(encoding='utf-8'))
        strings = json.loads((directory / 'strings.json').read_text(encoding='utf-8'))
        self._validate(main, strings)

        version_file = directory / 'version.json'
        version = (json.loads(version_file.read_text(encoding='utf-8'))
                   if version_file.exists() else {})

        tree_paths = {_normalize_key(p.stem): p for p in (directory / 'trees').glob('*.json')}
        trees = {}
        for civ in main['civs']:
            path = tree_paths.get(_normalize_key(civ))
            if path:
                trees[civ] = json.loads(path.read_text(encoding='utf-8'))

        indexes = {section: self._build_index(main, strings, section)
                   for section in self.SECTIONS}
        id_names = {section: {entry_id: self._resolve_name(entry, section, strings)
                              for entry_id, entry in main['data'][section].items()}
                    for section in self.SECTIONS}
        tree_units, tree_techs, unit_children = self._index_trees(trees)
        self._record_unknown_classes(main)
        return DataSnapshot(
            main=main,
            strings=strings,
            trees=trees,
            version=version,
            data={'main': main, 'strings': strings},
            indexes=indexes,
            names={section: sorted(name for name, _ in index.values())
                   for section, index in indexes.items()},
            id_names=id_names,
            tree_units=tree_units,
            tree_techs=tree_techs,
            unit_children=unit_children,
        )

    @staticmethod
    def _index_trees(trees):
        tree_units = defaultdict(dict)
        tree_techs = defaultdict(dict)
        children = defaultdict(set)
        for civ, tree in trees.items():
            for item in tree.get('units_techs', []):
                if item.get('use_type') == 'Unit':
                    uid = str(item.get('node_id'))
                    # a unit can appear twice in one tree (e.g. two buildings); keep an
                    # available entry over an unavailable one
                    if civ not in tree_units[uid] or not _is_available(tree_units[uid][civ]):
                        tree_units[uid][civ] = item
                    if item.get('link_node_type') in UNIT_LINK_TYPES and item.get('link_id') is not None:
                        children[str(item['link_id'])].add(uid)
                elif item.get('use_type') == 'Tech':
                    tree_techs[civ][_clean_tree_name(item.get('name')).lower()] = item
        return (dict(tree_units), dict(tree_techs),
                {parent: sorted(kids) for parent, kids in children.items()})

    def _swap_staging_into_place(self):
        current, old = self.current_dir, self.old_dir
        shutil.rmtree(old, ignore_errors=True)
        if current.exists():
            os.replace(current, old)
        os.replace(self.staging_dir, current)
        shutil.rmtree(old, ignore_errors=True)

    def _cleanup_legacy_files(self):
        """Remove cache files from the old flat layout (data.json, tree_*.json, *.meta)."""
        legacy = [self.data_dir / 'data.json', self.data_dir / 'strings.json']
        legacy += list(self.data_dir.glob('tree_*.json')) + list(self.data_dir.glob('*.meta'))
        for path in legacy:
            try:
                path.unlink()
            except FileNotFoundError:
                pass
            except OSError as e:
                log.debug("Could not remove legacy cache file %s: %s", path, e)

    @staticmethod
    def _counts(snapshot):
        data_section = snapshot.main.get('data', {})
        return {
            'civs': len(snapshot.main.get('civs', {})),
            'units': len(data_section.get('Unit', {})),
            'techs': len(data_section.get('Tech', {})),
            'buildings': len(data_section.get('Building', {})),
        }

    # ------------------------------------------------------------------
    # Armor classes
    # ------------------------------------------------------------------

    def _class_name(self, class_id):
        name = self.ARMOR_CLASSES.get(class_id)
        if name is None:
            if class_id not in self.unknown_armor_classes:
                self.unknown_armor_classes.add(class_id)
                log.warning("Unknown armor class %s in game data; add it to ARMOR_CLASSES",
                            class_id)
            name = f"Class {class_id}"
        return name

    def _record_unknown_classes(self, main):
        for section in ('Unit', 'Building'):
            for entry in main.get('data', {}).get(section, {}).values():
                for key in ('Armours', 'Attacks'):
                    for item in entry.get(key) or []:
                        if isinstance(item, dict) and 'Class' in item:
                            self._class_name(item['Class'])

    # ------------------------------------------------------------------
    # Parsing
    # ------------------------------------------------------------------

    def parse_armor(self, armor_data):
        """
        Parse armor data into readable format

        Input: [{'Amount': 2, 'Class': 4}, {'Amount': 0, 'Class': 8}, ...]
        Output: {'Melee': 2, 'Pierce': 2, 'Cavalry': 0, ...}
        """
        if not armor_data or not isinstance(armor_data, list):
            return {'Melee': 0, 'Pierce': 0}

        armor_dict = {}
        for armor in armor_data:
            if isinstance(armor, dict):
                class_id = armor.get('Class')
                amount = armor.get('Amount', 0)

                # Map base melee/pierce to simple names
                if class_id == 4:
                    armor_dict['Melee'] = amount
                elif class_id == 3:
                    armor_dict['Pierce'] = amount
                elif amount > 0 and class_id not in self.HIDDEN_CLASSES:
                    armor_dict[self._class_name(class_id)] = amount

        # Ensure Melee and Pierce are always present
        if 'Melee' not in armor_dict:
            armor_dict['Melee'] = 0
        if 'Pierce' not in armor_dict:
            armor_dict['Pierce'] = 0

        return armor_dict

    def parse_attacks(self, attack_data):
        """
        Parse attack bonuses into readable format

        Input: [{'Amount': 3, 'Class': 27}, {'Amount': 2, 'Class': 20}, ...]
        Output: {'vs Spearmen': 3, 'vs Siege Weapons': 2, ...}

        Note: Attacks are ONLY bonus damage. Base damage is stored separately in the 'Attack' field.
        Class IDs 3 and 4 are 'Base Pierce' and 'Base Melee' which are NOT bonuses.
        """
        if not attack_data:
            return {}

        attacks = {}

        # Handle different attack data formats
        if isinstance(attack_data, (int, float)):
            attacks['Base'] = attack_data
        elif isinstance(attack_data, list):
            for atk in attack_data:
                if isinstance(atk, dict):
                    class_id = atk.get('Class')
                    amount = atk.get('Amount', 0)

                    # Skip base melee (4) / base pierce (3) and placeholder classes
                    if amount > 0 and class_id not in self.HIDDEN_CLASSES:
                        attacks[f'vs {self._class_name(class_id)}'] = amount

        return attacks

    def parse_description_string(self, help_id):
        """
        Parse any description string from strings.json by its help ID.

        Works for units, technologies, and buildings. The developer-written
        strings are patch-accurate; when the game is updated the strings are
        updated too, so reading them directly keeps the bot correct for free.

        Returns a dict with keys:
            description  - first flavour sentence (after stripping the
                           "Create/Build/Research <name>" opener)
            strong_vs    - list of targets this entity is strong against
            weak_vs      - list of targets this entity is weak against
            effect       - first sentence from upgrade/effect block (techs)
        """

        strings = self.data.get('strings', {})
        raw = strings.get(str(help_id), '')

        empty = {'description': '', 'strong_vs': [], 'weak_vs': [], 'effect': ''}
        if not raw:
            return empty

        # --- flatten HTML ---
        text = re.sub(r'<br\s*/?>', '\n', raw, flags=re.IGNORECASE)
        text = re.sub(r'<b>(.*?)</b>', r'\1', text, flags=re.DOTALL)
        text = re.sub(r'<i>(.*?)</i>', r'\1', text, flags=re.DOTALL)
        text = re.sub(r'<[^>]+>', '', text)
        text = html_lib.unescape(text)
        # Remove angle-bracket template placeholders like hp, attack, etc.
        text = re.sub(r'[<>]', '', text)
        # Remove parenthetical cost/placeholder tokens
        text = re.sub(r'\([\w\s]+\)', '', text)
        # Collapse whitespace, keep newlines
        lines = [' '.join(l.split()) for l in text.splitlines()]
        lines = [l.strip() for l in lines if l.strip()]

        def split_targets(raw_text):
            """'Infantry and Foot Archers, Siege Weapons' -> list"""
            # Clean up the text first
            raw_text = raw_text.strip().rstrip('.')

            # Split by commas and 'and'
            parts = re.split(r',\s*', raw_text)
            result = []
            for part in parts:
                # Split by 'and' but preserve compound names like "Spearman-line"
                for s in re.split(r'\s+and\s+', part):
                    s = re.sub(r'^and\s+', '', s.strip(), flags=re.IGNORECASE)
                    s = s.strip()
                    if s:
                        result.append(s)
            return result

        strong_vs  = []
        weak_vs    = []
        description = ''
        effect     = ''

        full_text = ' '.join(lines)

        # Strong vs. / Weak vs. (units and buildings)
        # Try multiple patterns to catch variations

        # Pattern 1: "Strong vs. X, Y, and Z."
        m = re.search(r'[Ss]trong\s+vs\.?\s+([^.]+?)\.', full_text)
        if m:
            strong_vs = split_targets(m.group(1))

        # Pattern 2: "Weak vs. X, Y, and Z."
        m = re.search(r'[Ww]eak\s+vs\.?\s+([^.]+?)\.', full_text)
        if m:
            weak_vs = split_targets(m.group(1))

        # Pattern 3: Alternative "against" format
        if not strong_vs:
            m = re.search(r'[Ss]trong\s+against\s+([^.]+?)\.', full_text)
            if m:
                strong_vs = split_targets(m.group(1))

        if not weak_vs:
            m = re.search(r'[Ww]eak\s+against\s+([^.]+?)\.', full_text)
            if m:
                weak_vs = split_targets(m.group(1))

        # Effect sentence: content of the <i>Upgrades / Researching...</i> block,
        # expressed as the first sentence inside it (useful for tech descriptions).
        upgrades_match = re.search(
            r'[Uu]pgrades?[:\s]+(.+?)(?:Upgrades?|$)', full_text
        )
        if upgrades_match:
            effect_raw = upgrades_match.group(1).strip().rstrip('.')
            if effect_raw:
                effect = effect_raw[:200]

        # Flavour description: first sentence that is not the "Create/Build/
        # Research <name>" opener and does not contain counter or upgrade text.
        for line in lines:
            sentences = [s.strip() for s in line.split('.') if s.strip()]
            for sentence in sentences:
                low = sentence.lower()
                if re.match(r'^(create|build|research|train)\b', low):
                    continue
                if any(kw in low for kw in ('strong vs', 'weak vs', 'strong against', 'weak against', 'upgrades', 'researching')):
                    continue
                if len(sentence) > 10:
                    description = sentence
                    break
            if description:
                break

        return {
            'description': description,
            'strong_vs':   strong_vs,
            'weak_vs':     weak_vs,
            'effect':      effect,
        }

    # Keep the old name as an alias so existing callers don't break
    def parse_unit_description(self, help_id):
        return self.parse_description_string(help_id)

    def get_unit_classification(self, unit_data, display_name=''):
        """Determine unit classification based on unit data.
        Checks internal_name first, then falls back to the display name so that
        units whose internal_name does not match (e.g. stored as an abbreviation
        or numeric key) are still classified correctly.
        """
        classes = {a.get('Class') for a in unit_data.get('Armours') or [] if isinstance(a, dict)}
        for armor_class, label in self.CLASSIFICATION_BY_ARMOR:
            if armor_class in classes:
                return label

        unit_type = unit_data.get('internal_name', '').upper()
        # Combine both so either one can produce a match
        search = unit_type + ' ' + display_name.upper()

        if any(x in search for x in ['ARCH', 'XBOW', 'LARCH', 'ARBALEST', 'CROSSBOW']):
            if any(x in search for x in ['CAVALRY ARCH', 'CAV ARCH', 'HCAVAL', 'AARCH']):
                return 'Cavalry Archer'
            return 'Archer'
        elif any(x in search for x in ['SPEAR', 'PIKE', 'HALBERD']):
            return 'Infantry'
        elif any(x in search for x in ['SWORD', 'MILITIA', 'EAGLE', 'CONDOT',
                                       'CHAMPION', 'LONGSWORD', 'MAN-AT-ARMS']):
            return 'Infantry'
        elif any(x in search for x in ['KNIGHT', 'PALADIN', 'PALAD',
                                       'HUSSAR', 'LANCER', 'CAVALIER']):
            return 'Cavalry'
        elif 'CAVAL' in search and 'ARCH' not in search:
            return 'Cavalry'
        elif any(x in search for x in ['SCORP', 'ONAGER', 'ONAGR', 'TREBUCHET',
                                       'TREB', ' RAM', 'BMBC', 'CANNON',
                                       'MANGONEL', 'BALLISTA']):
            return 'Siege'
        elif any(x in search for x in ['MONK', 'PRIEST']):
            return 'Monk'
        elif any(x in search for x in ['SKIRMISHER', 'SKIRM']):
            return 'Archer'

        return 'Other'

    def get_unit_counters_from_data(self, unit_data, display_name=''):
        """Get counter information based on actual unit data.
        Only returns the unit classification label and any bonus damage targets
        derived from the unit attack classes. Strong-against and countered-by
        lists are intentionally absent; they come from parse_description_string.
        """
        classification = self.get_unit_classification(unit_data, display_name)

        # Parse attack bonuses to determine explicit bonus damage targets.
        # Classes 3 (Base Pierce) and 4 (Base Melee) are the unit's own base
        # damage, not bonus damage vs a target type, so they are skipped.
        attacks = unit_data.get('Attacks', [])
        bonus_damage_vs = []

        if isinstance(attacks, list):
            for atk in attacks:
                if isinstance(atk, dict):
                    class_id = atk.get('Class')
                    amount   = atk.get('Amount', 0)
                    if amount > 0 and class_id not in self.HIDDEN_CLASSES:
                        bonus_damage_vs.append(self._class_name(class_id))

        return {
            'classification': classification,
            'bonus_damage_vs': bonus_damage_vs,
        }

    def _resolve_name(self, entry, section, strings):
        """In-game display name of a Unit/Tech/Building entry (falls back to internal_name)"""

        lang_id = entry.get('LanguageNameId')
        if lang_id:
            string_id = str(lang_id + self.NAME_STRING_OFFSETS[section])
            name = strings.get(string_id)
            if name and isinstance(name, str) and len(name) < 100:
                cleaned = name.replace('<br>', ' ').replace('\n', ' ').strip()
                cleaned = re.sub(r'\s+', ' ', cleaned)
                if '<' not in cleaned and '>' not in cleaned and 2 < len(cleaned) < 50:
                    return cleaned

        internal = entry.get('internal_name', '')
        if internal and (any(c.islower() for c in internal) or ' ' in internal):
            return internal

        return None

    def _resolve_unit_name(self, unit_data, unit_id, strings):
        return self._resolve_name(unit_data, 'Unit', strings)

    def _help_string_id(self, entry):
        if entry.get('LanguageHelpId'):
            return entry['LanguageHelpId']
        lang_id = entry.get('LanguageNameId')
        return lang_id + self.HELP_STRING_OFFSET if lang_id else None

    def _describe(self, entry):
        help_id = self._help_string_id(entry)
        return self.parse_description_string(help_id) if help_id else dict(EMPTY_DESCRIPTION)

    def get_civ_parsed_info(self, civ_name):
        """Parse civ help string into structured data"""

        civ_data = self.get_civ_data(civ_name)
        if not civ_data:
            return None

        help_id = str(civ_data.get('help_string_id', ''))
        strings = self.data.get('strings', {})
        raw = strings.get(help_id, '')

        if not raw:
            return {
                'name': civ_data.get('name', civ_name),
                'civ_type': '',
                'bonuses': [],
                'unique_units': [],
                'unique_techs': [],
                'team_bonus': '',
            }

        def strip_tags(text):
            text = re.sub(r'<br\s*/?>', '\n', text, flags=re.IGNORECASE)
            text = re.sub(r'<b>(.*?)</b>', r'\1', text, flags=re.DOTALL)
            text = re.sub(r'<[^>]+>', '', text)
            text = html_lib.unescape(text)
            return text

        plain = strip_tags(raw)
        lines = [l.strip() for l in plain.splitlines()]
        lines = [l.lstrip('\u2022\u2023\u25E6\u2043').strip() for l in lines if l.strip()]

        result = {
            'name': civ_data.get('name', civ_name),
            'civ_type': '',
            'bonuses': [],
            'unique_units': [],
            'unique_techs': [],
            'team_bonus': '',
        }

        section = 'bonuses'
        for line in lines:
            low = line.lower()
            if not result['civ_type'] and 'civilization' in low:
                result['civ_type'] = line
                continue
            if low.startswith('unique unit'):
                section = 'unique_units'
                continue
            if low.startswith('unique tech'):
                section = 'unique_techs'
                continue
            if low.startswith('team bonus'):
                section = 'team_bonus'
                continue

            if section == 'bonuses':
                result['bonuses'].append(line)
            elif section == 'unique_units':
                result['unique_units'].append(line)
            elif section == 'unique_techs':
                result['unique_techs'].append(line)
            elif section == 'team_bonus':
                if result['team_bonus']:
                    result['team_bonus'] += ' ' + line
                else:
                    result['team_bonus'] = line

        return result

    def _build_index(self, main, strings, section):
        """lower-case display name -> (display name, id). Lowest ID wins on duplicates."""
        entries = main.get('data', {}).get(section, {})
        index = {}
        for entry_id in sorted(entries, key=lambda k: int(k) if str(k).isdigit() else 10**9):
            name = self._resolve_name(entries[entry_id], section, strings)
            if name and name.lower() not in index:
                index[name.lower()] = (name, entry_id)
        return index

    def _lookup(self, section, name):
        """(display name, raw entry) for an exact (case-insensitive) display name."""
        snapshot = self._snapshot
        found = snapshot.indexes.get(section, {}).get(name.lower())
        if not found:
            return None, None
        display_name, entry_id = found
        return display_name, snapshot.main['data'][section][entry_id]

    # ------------------------------------------------------------------
    # Lookups (in-memory only)
    # ------------------------------------------------------------------

    def get_civ_names(self):
        """Get list of all civilization names"""
        return sorted(self._snapshot.main.get('civs', {}).keys())

    def get_civ_data(self, civ_name):
        """Get civilization data by name"""
        civs = self._snapshot.main.get('civs', {})
        civ_name_lower = civ_name.lower()

        for name, data in civs.items():
            if name.lower() == civ_name_lower:
                return {'name': name, **data}
        return None

    def load_civ_tree(self, civ_name):
        """Get a civ's tech tree (downloaded together with the rest of the data)."""
        trees = self._snapshot.trees
        if civ_name in trees:
            return trees[civ_name]
        key = _normalize_key(civ_name)
        for name, tree in trees.items():
            if _normalize_key(name) == key:
                return tree
        return None

    def get_unit_names(self):
        """Get all unit names (sorted, unique)"""
        return list(self._snapshot.names.get('Unit', []))

    def get_unit_data(self, unit_name):
        """Get unit data by name with parsed armor and attacks"""
        resolved_name, raw = self._lookup('Unit', unit_name)
        if raw is None:
            return None
        unit_data = dict(raw)

        armor_raw = unit_data.get('Armours') or unit_data.get('Armor')
        unit_data['Armor_Parsed'] = self.parse_armor(armor_raw)

        attacks_raw = unit_data.get('Attacks') or unit_data.get('Attack')
        unit_data['Attacks_Parsed'] = self.parse_attacks(attacks_raw)

        # Classification label + bonus damage targets from the attack classes
        unit_data['Counter_Info'] = self.get_unit_counters_from_data(unit_data, resolved_name)

        # Counter info parsed directly from the official description string
        unit_data['Description_Info'] = self._describe(unit_data)
        unit_data['Unit_Id'] = self._snapshot.indexes['Unit'][resolved_name.lower()][1]

        return {'name': resolved_name, **unit_data}

    def search_units(self, query):
        """Return all units whose resolved name contains the query string."""
        snapshot = self._snapshot
        units = snapshot.main.get('data', {}).get('Unit', {})
        query_lower = query.lower()

        results = [
            {'name': name, **units[unit_id]}
            for key, (name, unit_id) in snapshot.indexes.get('Unit', {}).items()
            if query_lower in key
        ]
        return sorted(results, key=lambda u: u['name'])

    def get_tech_names(self):
        """Get all technology names"""
        return list(self._snapshot.names.get('Tech', []))

    def get_tech_data(self, tech_name):
        """Get technology data by name, with description attached."""
        name, data = self._lookup('Tech', tech_name)
        if data is None:
            return None
        result = {'name': name, **data}
        result['Description_Info'] = self._describe(data)
        return result

    def get_building_names(self):
        """Get all building names"""
        return list(self._snapshot.names.get('Building', []))

    def get_building_data(self, building_name):
        """Get building data by name, with description and armor attached."""
        name, data = self._lookup('Building', building_name)
        if data is None:
            return None
        result = {'name': name, **data}

        # Parse armor so HP/armor fields show correctly
        armor_raw = data.get('Armours') or data.get('Armor')
        result['Armor_Parsed'] = self.parse_armor(armor_raw)
        result['Description_Info'] = self._describe(data)
        return result

    def search_buildings(self, query):
        """Return all buildings whose name contains the query string."""
        snapshot = self._snapshot
        buildings = snapshot.main.get('data', {}).get('Building', {})
        query_lower = query.lower()

        results = [
            {'name': name, **buildings[building_id]}
            for key, (name, building_id) in snapshot.indexes.get('Building', {}).items()
            if query_lower in key
        ]
        return sorted(results, key=lambda b: b['name'])

    # ------------------------------------------------------------------
    # Tech tree queries (availability, production, upgrade lines, counters)
    # ------------------------------------------------------------------

    def _unit_nodes(self, unit_id):
        return self._snapshot.tree_units.get(str(unit_id), {})

    def _civ_key(self, civ):
        """Exact civ name as used in the trees, or None."""
        if not civ:
            return None
        key = _normalize_key(civ)
        return next((name for name in self._snapshot.trees if _normalize_key(name) == key), None)

    def get_unit_availability(self, unit_id):
        """Which civs can train a unit. None if the unit isn't in any tech tree."""
        nodes = self._unit_nodes(unit_id)
        if not nodes:
            return None
        civs = sorted(self._snapshot.trees)
        available = [civ for civ in civs if _is_available(nodes.get(civ))]
        kinds = {item.get('node_type') for item in nodes.values() if _is_available(item)}
        return {
            'available': available,
            'missing': [civ for civ in civs if civ not in available],
            'total': len(civs),
            'unique': 'UniqueUnit' in kinds,
            'regional': 'RegionalUnit' in kinds,
        }

    def get_unit_production(self, unit_id, civ=None):
        """{'building', 'age', 'age_id'}: where/when the unit is trained (most common across
        civs, or for one civ)."""
        nodes = self._unit_nodes(unit_id)
        civ = self._civ_key(civ)
        items = [nodes[civ]] if civ in nodes else [i for i in nodes.values() if _is_available(i)]
        if not items:
            return None
        (building_id, age_id), _ = Counter(
            (item.get('building_id'), item.get('age_id')) for item in items).most_common(1)[0]
        return {
            'building': self._snapshot.id_names.get('Building', {}).get(str(building_id), ''),
            'age': AGE_NAMES.get(age_id, ''),
            'age_id': age_id,
        }

    def get_upgrade_line(self, unit_id, civ=None):
        """The unit's upgrade line, base unit first. Each step has name, cost and research
        time of the upgrade, whether it's the requested unit, and (with civ) availability."""
        snapshot = self._snapshot
        nodes_by_unit = snapshot.tree_units
        unit_id = str(unit_id)
        if unit_id not in nodes_by_unit:
            return []
        civ = self._civ_key(civ)

        def node(uid):
            items = nodes_by_unit.get(uid, {})
            return items.get(civ) if civ in items else next(iter(items.values()), None)

        chain, seen = [unit_id], {unit_id}
        item = node(unit_id)
        while item and item.get('link_node_type') in UNIT_LINK_TYPES:
            parent = str(item.get('link_id'))
            if parent in seen or parent not in nodes_by_unit:
                break
            chain.insert(0, parent)
            seen.add(parent)
            item = node(parent)

        current = unit_id
        while True:
            children = [c for c in snapshot.unit_children.get(current, []) if c not in seen]
            if not children:
                break
            # this civ's branch if it has one, otherwise the branch most civs get
            children.sort(key=lambda c: (
                not _is_available(nodes_by_unit[c].get(civ)) if civ else False,
                -sum(map(_is_available, nodes_by_unit[c].values()))))
            current = children[0]
            chain.append(current)
            seen.add(current)

        upgrades = snapshot.main.get('data', {}).get('unit_upgrades', {})
        unit_names = snapshot.id_names.get('Unit', {})
        steps = []
        for index, uid in enumerate(chain):
            upgrade = upgrades.get(uid, {}) if index else {}
            steps.append({
                'id': uid,
                'name': unit_names.get(uid) or (node(uid) or {}).get('name', uid),
                'cost': upgrade.get('Cost'),
                'time': upgrade.get('ResearchTime'),
                'current': uid == unit_id,
                'available': _is_available(nodes_by_unit[uid].get(civ)) if civ else None,
                # False for another civ's exclusive upgrade (Imperial Skirmisher for Britons)
                'in_tree': (civ in nodes_by_unit[uid]) if civ else None,
            })
        return steps

    def _line_root(self, unit_id):
        line = self.get_upgrade_line(unit_id)
        return line[0]['id'] if line else str(unit_id)

    def get_bonus_damage_sources(self, unit_name):
        """Trainable units that deal bonus damage to this unit, grouped by upgrade line.

        Bonus per attacker = sum over its attack classes the target has armor in of
        max(0, attack - target armor in that class). Returns a list of dicts sorted by the
        largest bonus: {'name', 'min', 'max', 'members', 'unique'}.
        """
        snapshot = self._snapshot
        target_name, target = self._lookup('Unit', unit_name)
        if target is None:
            return []
        target_id = snapshot.indexes['Unit'][target_name.lower()][1]
        armor = {a['Class']: a.get('Amount', 0) for a in target.get('Armours') or []
                 if isinstance(a, dict) and a.get('Class') not in self.HIDDEN_CLASSES}
        units = snapshot.main['data']['Unit']
        target_root = self._line_root(target_id)

        lines = {}
        for name, uid in snapshot.indexes['Unit'].values():
            if not any(map(_is_available, self._unit_nodes(uid).values())):
                continue
            root = self._line_root(uid)
            if root == target_root:
                continue
            bonus = sum(max(0, attack.get('Amount', 0) - armor[attack['Class']])
                        for attack in units[uid].get('Attacks') or []
                        if isinstance(attack, dict) and attack.get('Class') in armor)
            if bonus <= 0:
                continue
            entry = lines.setdefault(root, {'root': snapshot.id_names['Unit'].get(root, name),
                                            'root_id': root,
                                            'min': bonus, 'max': bonus, 'members': [],
                                            'ids': {}, 'bonus': {}, 'unique': True})
            entry['min'], entry['max'] = min(entry['min'], bonus), max(entry['max'], bonus)
            entry['members'].append(name)
            entry['ids'][name] = uid
            entry['bonus'][name] = bonus
            entry['unique'] &= bool((self.get_unit_availability(uid) or {}).get('unique'))

        for root, entry in lines.items():
            order = {step['name']: i for i, step in enumerate(self.get_upgrade_line(root))}
            entry['members'].sort(key=lambda n: order.get(n, len(order)))
            # 'Spearman line' when the line's base unit itself qualifies; otherwise name the
            # members (the Savar is in the Knight line, but Knights get no bonus vs archers)
            if entry['root'] in entry['members']:
                entry['name'] = entry['root'] + (' line' if len(entry['members']) > 1 else '')
            else:
                entry['name'] = ' / '.join(entry['members'])
        return sorted(lines.values(), key=lambda e: (-e['max'], e['name']))

    def get_civ_tech_status(self, civ, tech_names):
        """{tech name: True/False/None} for one civ (None if the tech isn't in its tree)."""
        civ = self._civ_key(civ)
        techs = self._snapshot.tree_techs.get(civ, {})
        status = {}
        for name in tech_names:
            item = techs.get(name.lower())
            status[name] = _is_available(item) if item else None
        return status

    def get_data_info(self):
        """Get information about loaded data"""
        snapshot = self._snapshot
        counts = self._counts(snapshot)
        version = snapshot.version

        info = {
            'civs_count': counts['civs'],
            'units_count': counts['units'],
            'techs_count': counts['techs'],
            'buildings_count': counts['buildings'],
            'trees_count': len(snapshot.trees),
            'version_sha': version.get('sha', ''),
            'version_date': version.get('date', ''),
            'version_message': version.get('message', ''),
            'version_patch': version.get('patch', ''),
            'patch_notes_url': version.get('patch_notes_url', ''),
            'patch_date': version.get('patch_date', ''),
            'downloaded_at': version.get('downloaded_at', ''),
            'last_checked': self.last_checked.isoformat(timespec='seconds')
                            if self.last_checked else '',
            'last_check_error': self.last_check_error or '',
            'unknown_armor_classes': sorted(self.unknown_armor_classes),
        }
        # Kept for callers that used the old key
        info['last_update'] = info['downloaded_at']
        return info

    def commit_url(self, sha=None):
        sha = sha or self.version.get('sha')
        return f"https://github.com/{self.repo}/commit/{sha}" if sha else ''


if __name__ == '__main__':
    logging.basicConfig(level=logging.INFO, format='%(levelname)s %(name)s: %(message)s')
    dm = DataManager()
    for key, value in dm.get_data_info().items():
        print(f"{key}: {value}")
