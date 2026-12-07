"""Checks against the latest upstream data.

These run daily in CI (.github/workflows/upstream-data.yml), so a format change or a
new armor class in aoe2techtree shows up as a failing test instead of a broken bot.
"""
import pytest

from manager.data_manager import DataManager

pytestmark = pytest.mark.network


def test_snapshot_is_complete(live_dm):
    info = live_dm.get_data_info()
    assert info['civs_count'] >= 40
    assert info['units_count'] > 100
    assert info['techs_count'] > 100
    assert info['buildings_count'] > 20
    assert len(info['version_sha']) == 40


def test_every_civ_has_a_tech_tree(live_dm):
    missing = [civ for civ in live_dm.get_civ_names() if not live_dm.load_civ_tree(civ)]
    assert missing == []


def test_every_civ_has_bonuses(live_dm):
    for civ in live_dm.get_civ_names():
        parsed = live_dm.get_civ_parsed_info(civ)
        assert parsed['bonuses'], f"{civ} has no parsed bonuses"
        assert parsed['team_bonus'], f"{civ} has no parsed team bonus"


def test_all_armor_classes_are_known(live_dm):
    """Fails when a patch adds an armor class: add it to DataManager.ARMOR_CLASSES."""
    assert live_dm.unknown_armor_classes == set()


def test_string_id_offsets_match_the_civ_trees(live_dm):
    """The tree files list name/help string IDs; our offsets must agree with them."""
    section_for = {'Unit': 'Unit', 'UnitUpgrade': 'Unit', 'Tech': 'Tech',
                   'Building': 'Building'}
    data = live_dm.data['main']['data']
    checked = 0
    for tree in live_dm.civ_trees.values():
        for item in tree.get('units_techs', []) + tree.get('buildings', []):
            section = section_for.get(item.get('node_type') or item.get('use_type'))
            entry = data.get(section, {}).get(str(item.get('node_id')))
            if not entry or not entry.get('LanguageNameId') or not item.get('name_string_id'):
                continue
            offset = DataManager.NAME_STRING_OFFSETS[section]
            assert entry['LanguageNameId'] + offset == item['name_string_id'], item['id']
            # the site subtracts 79000 from help_string_id
            assert (entry['LanguageNameId'] + DataManager.HELP_STRING_OFFSET
                    == item['help_string_id'] - 79000), item['id']
            checked += 1
        break  # one civ is enough
    assert checked > 50


@pytest.mark.parametrize('section_names', ['get_unit_names', 'get_tech_names',
                                           'get_building_names'])
def test_names_are_display_names(live_dm, section_names):
    names = getattr(live_dm, section_names)()
    assert names and not [n for n in names if n.isdigit()]


def test_core_units_have_stats_and_counters(live_dm):
    knight = live_dm.get_unit_data('Knight')
    assert knight['HP'] > 0
    assert knight['Cost'].get('Gold')
    assert any('Spear' in target for target in knight['Description_Info']['weak_vs'])

    archer = live_dm.get_unit_data('Archer')
    assert archer['Description_Info']['weak_vs']

    pikeman = live_dm.get_unit_data('Pikeman')
    assert 'vs Cavalry' in pikeman['Attacks_Parsed']


def test_monk_and_siege_classes_are_labelled_correctly(live_dm):
    """Regression: the class map used to be shifted by one from class 19 onward."""
    monk = live_dm.data['main']['data']['Unit']
    by_name = {live_dm._resolve_unit_name(u, i, live_dm.data['strings']): u
               for i, u in monk.items()}
    classes = lambda name: {a['Class'] for a in by_name[name]['Armours']}  # noqa: E731
    assert 25 in classes('Monk') and DataManager.ARMOR_CLASSES[25] == 'Monks'
    assert 20 in classes('Trebuchet') and DataManager.ARMOR_CLASSES[20] == 'Siege Weapons'
    assert 30 in classes('Camel Rider') and DataManager.ARMOR_CLASSES[30] == 'Camels'


def test_techs_and_buildings_resolve(live_dm):
    loom = live_dm.get_tech_data('Loom')
    assert loom and loom['Description_Info']['description']
    castle = live_dm.get_building_data('Castle')
    assert castle and castle['HP'] > 0


def test_refresh_is_a_no_op_when_current(live_dm):
    result = live_dm.refresh()
    assert not result.downloaded


def test_civ_embeds_render_for_every_civ(live_retriever):
    from bot.formatting import (CIV_TYPE_STYLE, _style_parts, _tech_age, civ_embed,
                                split_name_detail, unique_tech_ages)
    for name in live_retriever.get_all_civs():
        civ = live_retriever.get_civ_info(name)
        embed = civ_embed(civ)
        assert len(embed) <= 6000 and all(len(f.value) <= 1024 for f in embed.fields), name
        # every civ type has an icon/color, and unique techs are Castle then Imperial
        assert all(t.lower() in CIV_TYPE_STYLE for _, t, _ in _style_parts(civ['civ_type'])), name
        ages = unique_tech_ages(civ['tech_tree'])
        assert [_tech_age(ages, split_name_detail(t)[0]) for t in civ['unique_techs']] == [3, 4], name


def test_tech_tree_queries(live_dm):
    uid = lambda name: live_dm.get_unit_data(name)['Unit_Id']  # noqa: E731
    line = [step['name'] for step in live_dm.get_upgrade_line(uid('Crossbowman'))]
    assert line[:3] == ['Archer', 'Crossbowman', 'Arbalester']
    assert live_dm.get_upgrade_line(uid('Crossbowman'))[1]['cost']

    archer = live_dm.get_unit_availability(uid('Archer'))
    assert len(archer['available']) > 40 and not archer['unique']
    mangudai = live_dm.get_unit_availability(uid('Mangudai'))
    assert mangudai['unique'] and mangudai['available'] == ['Mongols']

    production = live_dm.get_unit_production(uid('Archer'))
    assert production['building'] == 'Archery Range' and production['age'] == 'Feudal Age'

    sources = {e['name'] for e in live_dm.get_bonus_damage_sources('Knight')}
    assert 'Spearman line' in sources


def test_unit_types_come_from_armor_classes(live_dm):
    expected = {'Archer': 'Archer', 'Knight': 'Cavalry', 'Mangudai': 'Cavalry Archer',
                'Monk': 'Monk', 'Trebuchet': 'Siege', 'Galley': 'Ship', 'Spearman': 'Infantry',
                'Camel Rider': 'Camel'}
    for name, label in expected.items():
        assert live_dm.get_unit_data(name)['Counter_Info']['classification'] == label, name
