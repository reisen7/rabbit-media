from dataclasses import dataclass


@dataclass(frozen=True)
class CastDevice:
    id: str
    name: str
    location: str
    control_url: str

    def to_dict(self) -> dict:
        return {
            "id": self.id,
            "name": self.name,
            "location": self.location,
        }
