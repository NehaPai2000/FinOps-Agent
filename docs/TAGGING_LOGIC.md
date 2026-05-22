# Tag-based billing allocation

The agent maps every Azure resource cost row to a billing owner using tags from Azure Resource Graph.

Current owners:

- Cliq
- Croma
- TDL
- Unallocated

## Where to change logic

Edit:

```text
config/tag_allocation_rules.yaml
```

The code reads the YAML in:

```text
backend/app/services/tag_allocator.py
```

## Current behavior

- Primary allocation uses the `UCP_TagName` tag.
- Tag keys are matched case-insensitively.
- Tag values are matched case-insensitively.
- The tag value is split on `--`.
- The third segment determines owner.
- If the tag is missing, malformed, or unmapped, owner becomes `Unallocated` unless a fallback rule matches.

## UCP tag format

Expected format:

```text
UCP--<pillar>--<owner-segment>--<workload>
```

Examples:

```text
UCP--Compute--Cliq--Catalog
UCP--Compute--Cliq--ElasticSearch
UCP--Compute--Croma--Pricing
UCP--Compute--Platform--Observability
UCP--Storage--Platform--Catalog
```

Owner mapping from segment 3:

- `Cliq` → `Cliq`
- `Croma` → `Croma`
- `Platform` → `TDL`

## Example config

```yaml
default_owner: "Unallocated"

ucp_tag_name:
  tag_key: "UCP_TagName"
  delimiter: "--"
  owner_segment_index: 2
  owner_map:
    cliq: "Cliq"
    croma: "Croma"
    platform: "TDL"
```

This means `UCP_TagName=UCP--Compute--Platform--Search` is allocated to `TDL`.

## When you provide actual logic

Common options we can support:

1. Exact tag mapping
2. Prefix mapping
3. Regex mapping
4. Combination of multiple tags
5. Shared cost split by percentage
6. Resource group fallback mapping
7. Subscription fallback mapping

Example advanced logic we can add later:

```yaml
shared_splits:
  - match_any:
      environment: ["shared"]
    split:
      Cliq: 40
      Tata Neu: 60
```
