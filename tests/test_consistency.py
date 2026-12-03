from datetime import UTC, datetime, timedelta

from worldwide_tv_epg import checks
from worldwide_tv_epg.model import Programme
from worldwide_tv_epg.pipeline import consistency

NOW = datetime(2026, 12, 1, 12, 0, tzinfo=UTC)


def day(titles: list[str], offset: int = 0, minutes: int = 60, start: int = 0) -> list[Programme]:
    """A programme every `minutes`, titles in turn, from NOW + start + offset hours, over 24 hours."""
    out, t = [], NOW + timedelta(hours=start + offset)
    for i in range(24 * 60 // minutes):
        out.append(Programme(start=t, stop=t + timedelta(minutes=minutes), title=titles[i % len(titles)]))
        t += timedelta(minutes=minutes)
    return out


# one title per slot, none repeated in the day: a whole-hour shift cannot agree by chance
SHOWS = [f'{w} {n}' for n in ('Avenue', 'Bastion', 'Cosmos', 'Dune', 'Escale', 'Falaise', 'Granit', 'Horizon')
         for w in ('Les mystères de', 'Retour à', 'Destination', 'Le secret de', 'Enquête sur')]
OTHER = [f'{w} {n}' for n in ('Telediario', 'Deportes', 'Cine', 'Barrio', 'Suerte', 'Corazón', 'Noche', 'Mañana')
         for w in ('Especial', 'Gran', 'Directo', 'Clásico', 'Semana')]


def test_the_same_channel_agrees_with_other_times_and_wordings():
    other = [Programme(p.start + timedelta(minutes=4), p.stop, p.title.upper() + ' : épisode 3') for p in day(SHOWS)]
    p = consistency.pair('ch_x', 'a', 'b', day(SHOWS), other, NOW, hours=24)
    assert p.samples == 48 and p.share > 0.9 and not p.disagrees


def test_the_same_slots_agree_whatever_the_language():
    dutch = [Programme(p.start, p.stop, f'Programma {i}') for i, p in enumerate(day(SHOWS, minutes=50))]
    assert not consistency.pair('ch_x', 'a', 'b', day(SHOWS, minutes=50), dutch, NOW, hours=24).disagrees


def test_two_channels_on_an_hourly_grid_do_not_agree_by_their_slots():
    assert consistency.pair('ch_x', 'a', 'b', day(SHOWS), day(OTHER), NOW, hours=24).disagrees


def test_another_channel_disagrees():
    other = day(OTHER, minutes=50)
    p = consistency.pair('ch_x', 'a', 'b', day(SHOWS), other, NOW, hours=24)
    assert p.disagrees and p.shift == 0 and p.share < consistency.ALERT


def test_a_feed_one_hour_early_is_a_time_offset():
    p = consistency.pair('ch_x', 'a', 'b', day(SHOWS, minutes=45), day(SHOWS, offset=-1, minutes=45), NOW,
                         hours=24)
    assert p.disagrees and p.shift == 1


def test_a_filler_guide_gives_no_verdict():
    for filler in (['No Data'], ['Programmvorschau'], ['TV Berlin', 'TV Berlin (Wh.)']):
        assert consistency.pair('ch_x', 'a', 'b', day(SHOWS), day(filler), NOW, hours=24) is None


def test_only_channels_given_by_several_feeds_are_compared():
    candidates = {'ch_one': {'a': day(SHOWS)},
                  'ch_two': {'a': day(SHOWS), 'b': day(SHOWS), 'c': day(OTHER)}}
    pairs = consistency.check(candidates, {'ch_one': 'a', 'ch_two': 'b'}, NOW, hours=24)
    assert [(p.chosen, p.other, p.disagrees) for p in pairs] == [('b', 'a', False), ('b', 'c', True)]


def test_the_report_lists_the_disagreements_time_offsets_first():
    found = [{'channel': 'ch_x', 'name': 'Dark', 'chosen': 'a', 'other': 'b', 'agree': 0, 'samples': 20, 'shift': 0},
             {'channel': 'ch_y', 'name': 'France 3', 'chosen': 'a', 'other': 'c', 'agree': 30, 'samples': 96,
              'shift': 1}]
    lines = checks.disagreements({'compared': 10, 'disagreements': found})
    assert '**2 disagreements**' in lines[3]
    assert lines[-2:] == ['| France 3 `ch_y` | a | c | 30/96 | times 1 h apart (other feed earlier) |',
                          '| Dark `ch_x` | a | b | 0/20 | different programmes |']
    assert checks.disagreements(None) == []


def test_the_report_sums_up_the_mapping():
    mapping = {'feeds': {'a': {'mapped': {'x': ['ch_1', 'alias'], 'y': ['ch_2', 'name']}, 'unmapped': {'z': 'Z'}}},
               'dead_aliases': [['a', 'old', 'ch_9']]}
    lines = checks.mapping_summary(mapping)
    assert lines[3] == 'Guide channels mapped: **2** (alias 1, name 1), not mapped: 1.'
    assert lines[4].endswith('a:old -> ch_9') and checks.mapping_summary(None) == []
