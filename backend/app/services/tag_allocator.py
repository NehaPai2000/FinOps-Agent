from pathlib import Path
from typing import Any, Dict
import yaml


class TagAllocator:
    def __init__(self, rules_path: str):
        self.rules_path = Path(rules_path)
        self.config = self._load()

    def _load(self) -> Dict[str, Any]:
        if not self.rules_path.exists():
            return {'default_owner': 'Unallocated', 'rules': []}
        with self.rules_path.open('r', encoding='utf-8') as f:
            return yaml.safe_load(f) or {'default_owner': 'Unallocated', 'rules': []}

    @staticmethod
    def _normalise_tags(tags: Dict[str, Any] | None) -> Dict[str, str]:
        tags = tags or {}
        return {str(k).strip().lower(): str(v).strip().lower() for k, v in tags.items() if v is not None}

    def _allocate_from_ucp_tag_name(self, norm_tags: Dict[str, str]) -> str | None:
        cfg = self.config.get('ucp_tag_name') or {}
        if not cfg:
            return None

        tag_key = str(cfg.get('tag_key', 'UCP_TagName')).strip().lower()
        raw_value = norm_tags.get(tag_key)
        if not raw_value:
            return None

        delimiter = str(cfg.get('delimiter', '--') or '--')
        try:
            owner_segment_index = int(cfg.get('owner_segment_index', 2))
        except (TypeError, ValueError):
            owner_segment_index = 2

        parts = [part.strip() for part in raw_value.split(delimiter)]
        if owner_segment_index < 0 or owner_segment_index >= len(parts):
            return None

        owner_key = parts[owner_segment_index].lower()
        owner_map = {str(k).strip().lower(): str(v).strip() for k, v in (cfg.get('owner_map') or {}).items()}
        return owner_map.get(owner_key)

    def allocate_owner(self, tags: Dict[str, Any] | None) -> str:
        norm_tags = self._normalise_tags(tags)
        owner_from_ucp = self._allocate_from_ucp_tag_name(norm_tags)
        if owner_from_ucp:
            return owner_from_ucp

        for rule in self.config.get('rules', []):
            match_any = rule.get('match_any', {}) or {}
            for key, expected_values in match_any.items():
                actual = norm_tags.get(str(key).lower())
                if actual and actual in {str(v).lower() for v in expected_values}:
                    return rule.get('owner', self.config.get('default_owner', 'Unallocated'))
        return self.config.get('default_owner', 'Unallocated')
