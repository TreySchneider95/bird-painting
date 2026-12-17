"""The shared test-species catalog (catalog/species.json)."""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from pathlib import Path

_BINOMIAL = re.compile(r"^[A-Z][a-z]+ [a-z][a-z-]+$")


@dataclass(frozen=True)
class Species:
    scientific: str
    common: str
    rarity: str = "common"
    artwork: bool = True
    aliases: tuple[str, ...] = ()


class Catalog:
    def __init__(self, species: list[Species]):
        self.species = species
        self._index: dict[str, Species] = {}
        for entry in species:
            for key in (entry.scientific, entry.common, *entry.aliases):
                self._index[self._key(key)] = entry

    @staticmethod
    def _key(name: str) -> str:
        return re.sub(r"[^a-z]", "", name.lower())

    @classmethod
    def load(cls, path: Path) -> Catalog:
        if not path.exists():
            return cls([])
        raw = json.loads(path.read_text())
        return cls(
            [
                Species(
                    scientific=item["scientific"],
                    common=item["common"],
                    rarity=item.get("rarity", "common"),
                    artwork=item.get("artwork", True),
                    aliases=tuple(item.get("aliases", ())),
                )
                for item in raw["species"]
            ]
        )

    def resolve(self, name: str) -> Species:
        """By scientific name, common name or alias (case and punctuation
        ignored). An unknown but well-formed binomial is accepted as-is, so any
        BirdNET label can be simulated."""
        found = self._index.get(self._key(name))
        if found:
            return found
        cleaned = " ".join(name.replace("_", " ").split())
        if _BINOMIAL.match(cleaned):
            return Species(scientific=cleaned, common=cleaned, rarity="unknown", artwork=False)
        raise KeyError(name)

    def by_rarity(self, rarity: str) -> list[Species]:
        return [s for s in self.species if s.rarity == rarity]
