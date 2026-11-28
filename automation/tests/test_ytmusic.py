"""YouTube Music adapter without the network: a fake client stands in for ytmusicapi."""

from takasaki import model as m
from takasaki.store import Dataset
from takasaki.ytmusic import align, apply_matches, matches_from_review, plan_release, review_doc


def _names(ja: str) -> m.Names:
    return m.Names(ja=ja, rom=ja, ko=ja)


class FakeClient:
    def __init__(self, albums: dict[str, dict], search: dict[str, list[str]] | None = None, dead: set[str] = frozenset()):
        self.albums, self.search, self.dead = albums, search or {}, dead
        self.songs: dict[str, list[str]] = {}  # song search → the albums its songs sit on

    def album(self, browse_id: str) -> dict:
        return self.albums[browse_id]

    def search_albums(self, query: str) -> list[dict]:
        return [{"browse_id": b} for b in self.search.get(query, list(self.albums))]

    def artist_albums(self, names: m.Names) -> list[dict]:
        return []

    def search_song_albums(self, query: str) -> list[dict]:
        return [{"browse_id": b, "title": self.albums[b]["title"]} for b in self.songs.get(query, [])]

    def status(self, video_id: str) -> str:
        return "UNPLAYABLE" if video_id in self.dead else "OK"


def _album(title: str, *tracks: tuple[str, str]) -> dict:
    return {"title": title, "year": "2020", "tracks": [{"title": t, "video_id": v, "available": True} for t, v in tracks]}


def _ds(editions: list[m.Edition] | None = None, streaming: list[m.Streaming] | None = None) -> Dataset:
    ds = Dataset()
    ds.projects["p"] = m.Project(id="p", names=_names("P"))
    for slug, title in [("a", "曲A"), ("b", "曲B")]:
        ds.works[f"p/{slug}"] = m.Work(id=f"p/{slug}", project="p", title=_names(title), recordings=[
            m.Recording(id="original"),
            m.Recording(id="off-vocal", kind="off_vocal", title=_names(f"{title} (Off Vocal)")),
        ])
    tracks = [m.Track(no=i, recording=r) for i, r in enumerate(["p/a#original", "p/b#original", "p/a#off-vocal", "p/b#off-vocal"], 1)]
    ds.releases["p/r"] = m.Release(id="p/r", title=_names("曲A / 曲B"), projects=["p"], release_date=None,
                                   editions=editions or [], discs=[m.Disc(tracks=tracks)], streaming=streaming or [])
    return ds


def test_align_in_order_and_version_markers():
    rows = ["One More Sunshine Story (Album Version)", "曲B", "曲B (Off Vocal)"]
    # the album may omit a version marker the release prints; an exact match wins over a marker match
    assert align(["One More Sunshine Story", "曲B (Off Vocal)"], rows) == [(0, 0), (1, 2)]
    assert align(["曲B", "曲B"], rows) == [(0, 1)]  # a later album track cannot reuse a row


def test_single_album_is_applied_and_dead_ids_replaced():
    ds = _ds(streaming=[m.Streaming(tracks={"1-1": "deadA"})])
    client = FakeClient({"MPREb_1": _album("曲A / 曲B", ("曲A", "newA"), ("曲B", "newB"))}, dead={"deadA"})
    rel = ds.releases["p/r"]
    matches, ok = plan_release(client, ds, rel)
    assert ok
    out = apply_matches(client, rel, matches, "2026-10-17")
    assert (out.added, out.replaced) == (1, 1)
    assert rel.streaming[0].tracks == {"1-1": "newA", "1-2": "newB"} and rel.streaming[0].browse_id == "MPREb_1"


def test_quotes_dots_and_soundtrack_notes():
    # the official lists print curly quotes and ・・・; YouTube Music straight quotes, … and the soundtrack's note
    rows = ["KOKORO Magic “A to Z”", "僕らの走ってきた道は・・・", "START:DASH!!"]
    album = ['KOKORO Magic "A to Z" (国木田花丸 Solo Ver.)', "僕らの走ってきた道は… (黒澤ルビィ Solo Ver.)", "START:DASH!! [第13話挿入歌]"]
    assert align(album, rows) == [(0, 0), (1, 1), (2, 2)]


def test_albums_of_the_same_songs_are_told_apart_by_title():
    # 永久hours Solo Concert starring …: every member's album has the same songs
    ds = _ds()
    rel = ds.releases["p/r"]
    rel.title = _names("Solo Concert starring A")
    client = FakeClient({"MPREb_b": _album("Solo Concert starring B", ("曲A", "bA"), ("曲B", "bB")),
                         "MPREb_a": _album("Solo Concert starring A", ("曲A", "aA"), ("曲B", "aB"))})
    matches, ok = plan_release(client, ds, rel)
    assert ok and matches[0].chosen.browse_id == "MPREb_a"


def test_a_reissue_has_no_album_of_its_own():
    # μ's 2024 L-jacket reissues: the same recordings, the album is the 2010 single's; the reissue takes its main URL
    import datetime as dt
    ds = _ds()
    old = ds.releases["p/r"]
    old.release_date = dt.date(2010, 1, 1)
    new = old.model_copy(update={"id": "p/r2", "release_date": dt.date(2024, 3, 27)}, deep=True)
    ds.releases["p/r2"] = new
    client = FakeClient({"MPREb_1": _album("曲A / 曲B", ("曲A", "vA"), ("曲B", "vB"))})
    claimed: dict[str, str] = {}
    for rel in (old, new):  # oldest first, as the command runs
        matches, ok = plan_release(client, ds, rel, claimed)
        assert ok
        apply_matches(client, rel, matches, "2026-10-21")
    assert old.streaming[0].browse_id == "MPREb_1" and new.streaming == []
    assert matches[0].reason == "reissue of p/r"
    # a reissue that took the album in an earlier run gives it up
    new.streaming = [m.Streaming(browse_id="MPREb_1", tracks={"1-1": "vA", "1-2": "vB"})]
    matches, ok = plan_release(client, ds, new)
    apply_matches(client, new, matches, "2026-10-21")
    assert ok and new.streaming == []


def test_live_stored_id_is_kept():
    ds = _ds(streaming=[m.Streaming(tracks={"1-1": "liveA"})])
    client = FakeClient({"MPREb_1": _album("曲A / 曲B", ("曲A", "newA"), ("曲B", "newB"))})
    rel = ds.releases["p/r"]
    out = apply_matches(client, rel, plan_release(client, ds, rel)[0], "2026-10-17")
    assert rel.streaming[0].tracks["1-1"] == "liveA" and out.kept_live
    assert review_doc(rel, [], out.kept_live)["type"] == "ytm-change"


def test_edition_labels_and_siblings():
    eds = [m.Edition(id="e1", label=_names("上原歩夢盤")), m.Edition(id="e2", label=_names("中須かすみ盤"))]
    ds = _ds(editions=eds)
    # only the second edition is on YouTube Music: the first must not take an album named after the second
    client = FakeClient({"MPREb_k": _album("曲A / 曲B【中須かすみ盤】", ("曲A", "kA"), ("曲B", "kB"))})
    rel = ds.releases["p/r"]
    matches, ok = plan_release(client, ds, rel)
    assert ok and matches[0].chosen is None and matches[0].reason == "sibling" and matches[1].chosen
    apply_matches(client, rel, matches, "2026-10-17")
    assert [(s.editions, s.browse_id) for s in rel.streaming] == [(["e2"], "MPREb_k")]


def test_ambiguous_release_goes_to_review_and_applies_offline():
    ds = _ds()
    client = FakeClient({"MPREb_1": _album("x", ("曲A", "1A"), ("曲B", "1B")), "MPREb_2": _album("y", ("曲A", "2A"), ("曲B", "2B"))})
    rel = ds.releases["p/r"]
    matches, ok = plan_release(client, ds, rel)
    assert not ok
    doc = review_doc(rel, matches)
    pick = next(c["n"] for c in doc["items"][0]["candidates"] if c["browse_id"] == "MPREb_2")
    rid, picked = matches_from_review(doc, f"pick:{pick}")
    apply_matches(None, ds.releases[rid], picked, "2026-10-17")
    assert rel.streaming[0].tracks == {"1-1": "2A", "1-2": "2B"}


def test_one_song_single_is_not_the_cd():
    ds = _ds()
    client = FakeClient({"MPREb_s": _album("曲A", ("曲A", "sA"))})  # every album track is in the release, but 曲B is missing
    matches, ok = plan_release(client, ds, ds.releases["p/r"])
    assert not ok and matches[0].chosen is None


def test_album_labelled_for_another_edition_is_refused_even_alone():
    ds = _ds(editions=[m.Edition(id="e1", label=_names("虹ヶ咲学園スクールアイドル同好会盤"))])
    client = FakeClient({"MPREb_l": _album("曲A / 曲B【Liella!盤】", ("曲A", "lA"), ("曲B", "lB"))})
    matches, ok = plan_release(client, ds, ds.releases["p/r"])
    assert not ok and matches[0].chosen is None


def test_an_edition_album_only_a_song_search_finds():
    """Album search returns one edition's album; the other edition's comes from searching its songs."""
    eds = [m.Edition(id="e1", label=m.Names(ja="A盤")), m.Edition(id="e2", label=m.Names(ja="B盤"))]
    ds = _ds(editions=eds)
    client = FakeClient({"MPREb_A": _album("曲A / 曲B【A盤】", ("曲A", "a1"), ("曲B", "b1")),
                         "MPREb_B": _album("曲A / 曲B【B盤】", ("曲A", "a2"), ("曲B", "b2")),
                         "MPREb_X": _album("別の曲", ("曲A", "x"))}, search={})
    client.search_albums = lambda query: [{"browse_id": "MPREb_A"}]  # album search never returns the B盤 album
    client.songs = {"曲A 曲A / 曲B": ["MPREb_B", "MPREb_X"]}
    matches, ok = plan_release(client, ds, ds.releases["p/r"])
    assert ok
    chosen = {em.edition: em.chosen.browse_id for em in matches if em.chosen}
    assert chosen == {"e1": "MPREb_A", "e2": "MPREb_B"}


def test_a_song_search_album_another_release_has_is_not_this_one():
    """A live CD's song turns up on its studio single, which another release already has: still absent."""
    ds = _ds()
    ds.releases["p/s"] = m.Release(id="p/s", title=_names("曲A"), projects=["p"], release_date=None,
                                   discs=[m.Disc(tracks=[m.Track(no=1, recording="p/a#original")])],
                                   streaming=[m.Streaming(browse_id="MPREb_S", tracks={"1-1": "s1"})])
    client = FakeClient({"MPREb_S": _album("曲A", ("曲A", "s1"))}, search={})
    client.search_albums = lambda query: []
    client.songs = {"曲A 曲A / 曲B": ["MPREb_S"]}
    matches, ok = plan_release(client, ds, ds.releases["p/r"])
    assert ok and [em.reason for em in matches] == ["absent"]


def test_a_box_set_matches_one_album_per_disc():
    """No album has the whole box; each disc is an album of its own (Complete BEST BOX Chapter.01–…)."""
    ds = _ds()
    rel = ds.releases["p/r"]
    rel.discs = [m.Disc(tracks=[m.Track(no=1, recording="p/a#original")]),
                 m.Disc(disc=2, tracks=[m.Track(no=1, recording="p/b#original")])]
    client = FakeClient({"MPREb_1": _album("BOX Chapter.01", ("曲A", "a1")),
                         "MPREb_2": _album("BOX Chapter.02", ("曲B", "b1"))})
    matches, ok = plan_release(client, ds, rel)
    assert ok and [c.browse_id for c in matches[0].albums] == ["MPREb_1", "MPREb_2"]
    apply_matches(client, rel, matches, "2026-01-01")
    assert [(s.browse_id, s.tracks) for s in rel.streaming] == [("MPREb_1", {"1-1": "a1"}), ("MPREb_2", {"2-1": "b1"})]


def test_a_box_set_disc_album_another_release_has_stays_that_release_s():
    ds = _ds()
    rel = ds.releases["p/r"]
    rel.discs = [m.Disc(tracks=[m.Track(no=1, recording="p/a#original")]),
                 m.Disc(disc=2, tracks=[m.Track(no=1, recording="p/b#original")])]
    ds.releases["p/s"] = m.Release(id="p/s", title=_names("曲A"), projects=["p"], release_date=None,
                                   discs=[m.Disc(tracks=[m.Track(no=1, recording="p/a#original")])],
                                   streaming=[m.Streaming(browse_id="MPREb_1", tracks={"1-1": "a1"})])
    client = FakeClient({"MPREb_1": _album("BOX Chapter.01", ("曲A", "a1")),
                         "MPREb_2": _album("BOX Chapter.02", ("曲B", "b1"))})
    matches, ok = plan_release(client, ds, rel)
    assert not ok and matches[0].albums == []
