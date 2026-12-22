"""Storage and API contracts. Provider credentials never enter a Score."""

from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

Hand = Literal["L", "R", "L2", "R2"]
Style = Literal["lyrical", "classical", "anime", "jazz", "minimal"]
StemID = Literal["vocals", "piano", "bass", "guitar", "drums", "other"]
Part = Literal["primo", "secondo"]


class SectionPatch(BaseModel):
    id: str = Field(min_length=1, max_length=32)
    style: Style | None = None
    density: int | None = Field(default=None, ge=0, le=100)
    energy: int | None = Field(default=None, ge=0, le=100)
    octave: int | None = Field(default=None, ge=-1, le=1)
    sparse: bool | None = None


class Settings(BaseModel):
    style: Style = "lyrical"
    difficulty: Literal["easy", "medium", "hard"] = "medium"
    mode: Literal["solo", "duet"] = "solo"
    span: int = Field(default=12, ge=5, le=18)
    density: int = Field(default=56, ge=0, le=100)
    energy: int = Field(default=60, ge=0, le=100)
    bpm: float | None = Field(default=None, ge=20, le=300)
    pedal: bool = True
    pedal_beats: Literal[1, 2, 4] = 2
    fidelity: int = Field(default=88, ge=0, le=100)
    independence: int = Field(default=45, ge=0, le=100)
    reference_strength: int = Field(default=50, ge=0, le=100)
    section_plan: list[SectionPatch] = Field(default_factory=list, max_length=420)


class Provider(BaseModel):
    local_model: bool = False
    preferences: str = Field(default="", max_length=1200)
    share_comments: bool = False
    url: str = Field(default="", max_length=500)
    key: str = Field(default="", max_length=2048, repr=False)
    model: str = Field(default="", max_length=150)


class Credits(BaseModel):
    composer: str = Field(default="", max_length=100)
    arranger: str = Field(default="", max_length=100)


class Input(Credits):
    offset: float | None = Field(default=None, ge=0, le=60)
    demucs: bool = False
    partNames: list[StemID] = Field(default_factory=list, max_length=6)
    indexed: list[str] = Field(default_factory=list, max_length=12)
    title: str = Field(default="", max_length=100)
    prompt: str = Field(default="", max_length=4000)
    settings: Settings = Field(default_factory=Settings)
    config: Provider = Field(default_factory=Provider)


class Note(BaseModel):
    model_config = ConfigDict(allow_inf_nan=False)
    id: str = Field(min_length=1, max_length=128)
    t: float = Field(ge=0, le=3200, multiple_of=0.25)
    d: float = Field(ge=0.25, le=64, multiple_of=0.25)
    p: int = Field(ge=21, le=108)
    v: int = Field(ge=1, le=127)
    hand: Hand


class Message(BaseModel):
    text: str = Field(min_length=1, max_length=4000)
    start: float = Field(ge=0, le=3200)
    end: float = Field(gt=0, le=3264)
    hand: Literal["all", "L", "R", "L2", "R2"] = "all"


class Revision(BaseModel):
    base: int = Field(ge=1)
    title: str | None = Field(default=None, min_length=1, max_length=100)
    credits: Credits | None = None
    trace: list[str] | None = Field(default=None, max_length=100)
    notes: list[Note] | None = Field(default=None, min_length=1, max_length=30000)
    message: Message | None = None
    restore: int | None = Field(default=None, ge=1)
    label: str = Field(default="手动校订", max_length=100)
    bpm: float | None = Field(default=None, ge=20, le=300)


class RequestEdit(BaseModel):
    base: int
    message: Message
    config: Provider = Field(default_factory=Provider)


def validate_notes(score):
    notes = score["notes"]
    if not notes or len(notes) > 30000 or len({n["id"] for n in notes}) != len(notes):
        raise ValueError("请保留 1 至 30000 个不同编号的音符。")
    if score["settings"]["mode"] == "solo" and any(
        n["hand"].endswith("2") for n in notes
    ):
        raise ValueError("独奏仅支持两只手。")
    if max(n["t"] + n["d"] for n in notes) * 60 / score["bpm"] > 620:
        raise ValueError("单曲最长约 10 分钟。请提高速度或分段导入。")


class SheetRequest(BaseModel):
    base: int = Field(ge=1)
    notes: list[Note] | None = Field(default=None, min_length=1, max_length=30000)
    bpm: float | None = Field(default=None, ge=20, le=300)
    part: Part | None = None
    source: bool = False
    page: int = Field(default=1, ge=1, le=2000)


class SourceNote(BaseModel):
    t: float = Field(ge=0, le=3264)
    d: float = Field(gt=0, le=3264)
    v: int = Field(default=75, ge=1, le=127)
    p: int = Field(ge=0, le=127)
    confidence: float | None = Field(default=None, ge=0, le=1)


_TRACK_NOTE_LIMIT = 50_000


class Track(BaseModel):
    id: str = Field(pattern=r"^[a-zA-Z0-9_-]{1,60}$")
    name: str = Field(max_length=160)
    program: int = Field(default=0, ge=0, le=127)
    percussion: bool = False
    confidence: float = Field(default=1, ge=0, le=1)
    notes: list[SourceNote] = Field(max_length=_TRACK_NOTE_LIMIT)


class Chord(BaseModel):
    t: float = Field(ge=0, le=3264)
    root: int = Field(ge=0, le=11)
    minor: bool


class Texture(BaseModel):
    mask: int = Field(ge=1, le=255)
    motion: Literal["arch", "wave", "still", "up", "down", "dip"]
    blocks: int = Field(ge=0, le=100)
    leaps: int = Field(ge=0, le=100)
    count: int = Field(gt=0, le=10000000)


Role = Literal["intro", "verse", "build", "chorus", "bridge", "outro"]


class TransferStats(BaseModel):
    bars: int = Field(ge=0, le=4000)
    octave_doubling: float = Field(ge=0, le=1)
    density_change: float = Field(ge=-1e6, le=1e6)
    phrase_fill: float = Field(ge=0, le=1)
    bass_motion: float = Field(ge=0, le=127)


class Alignment(BaseModel):
    phase_steps: int | None = Field(default=None, ge=-7, le=8)
    transpose_pc: int | None = Field(default=None, ge=0, le=11)
    matched: int = Field(ge=0, le=4000)
    source_bars: int = Field(ge=0, le=4000)
    arrangement_bars: int = Field(ge=0, le=4000)
    confidence: float = Field(ge=0, le=1)
    hand_split: Literal["tracks", "inferred", "explicit"]
    overall: TransferStats
    roles: dict[Role, TransferStats]


class Profile(BaseModel):
    pair: Alignment | None = None
    role_motifs: dict[Role, Annotated[list[Texture], Field(max_length=12)]] | None = (
        None
    )
    name: str = Field(max_length=160)
    density: float = Field(ge=0, le=1e7)
    span: float = Field(ge=0, le=127)
    velocity: int = Field(ge=0, le=127)
    arpeggio: float = Field(ge=0, le=1)
    motifs: list[Texture] = Field(default_factory=list, max_length=12)


class Comment(Message):
    rev: int = Field(default=1, ge=1, le=1_000_000)


class Acceptance(BaseModel):
    model_config = ConfigDict(extra="forbid")
    base: int = Field(ge=1, le=1_000_000)


class ChangeSet(BaseModel):
    added: int = Field(ge=0, le=30000)
    removed: int = Field(ge=0, le=30000)
    modified: int = Field(ge=0, le=30000)
    pitch: int = Field(ge=0, le=30000)
    velocity: int = Field(ge=0, le=30000)
    onset: int = Field(ge=0, le=30000)
    duration: int = Field(ge=0, le=30000)
    start: float = Field(ge=0, le=3200)
    end: float = Field(gt=0, le=3264)
    hands: list[Hand] = Field(max_length=4)


class Receipt(BaseModel):
    base: int = Field(ge=1, le=1_000_000)
    rev: int = Field(ge=1, le=1_000_000)
    tools: list[
        Literal["inspect", "audit", "propose", "finish", "rejected", "local"]
    ] = Field(max_length=12)
    diff: ChangeSet


class Snapshot(Credits):
    receipts: list[Receipt] | None = Field(default=None, max_length=200)
    title: str = Field(min_length=1, max_length=100)
    settings: Settings
    notes: list[Note] = Field(min_length=1, max_length=30000)
    bpm: float = Field(ge=20, le=300)
    sourceBpm: float | None = Field(default=None, ge=20, le=300)
    offset: float = Field(default=0, ge=0, le=600)
    beats: float | None = Field(default=None, gt=0, le=3264)
    references: list[Profile] = Field(default_factory=list, max_length=12)
    comments: list[Comment] = Field(default_factory=list, max_length=5000)
    prompt: str = Field(default="", max_length=4000)
    trace: list[str] = Field(default_factory=list, max_length=2000)
    summary: str = Field(default="", max_length=4096)
    melody: list[SourceNote] = Field(default_factory=list, max_length=30000)
    chords: list[Chord] = Field(default_factory=list, max_length=4000)
    tracks: list[Track] = Field(default_factory=list, max_length=64)

    @field_validator("tracks")
    @classmethod
    def exportable_tracks(cls, tracks: list[Track]) -> list[Track]:
        if len({t.id for t in tracks}) != len(tracks):
            raise ValueError("原曲音轨编号不能重复。")
        # Six native stems may each contain up to 50,000 events. The stricter
        # MIDI transcription budget does not apply to multi-stem projects.
        if sum(len(t.notes) for t in tracks) > 6 * _TRACK_NOTE_LIMIT:
            raise ValueError("原曲音轨合计最多支持 30 万个音符。")
        # Match MusicXML's drums convention if a snapshot omits the flag.
        tracks = [
            t.model_copy(update={"percussion": True})
            if t.id == "drums" and "percussion" not in t.model_fields_set
            else t
            for t in tracks
        ]
        sounding = [t for t in tracks if t.notes]
        if sum(not t.percussion for t in sounding) > 15:
            raise ValueError("单个 GM 文件最多支持 15 个独立的非打击乐声部。")
        # ZIP export includes a source score only if it has actual events.
        return tracks if sounding else []
