# ADR-0102 Feature flags

> 架空のデータ / synthetic

Date: 2022-11-21

## Decision

We keep feature flags in our own database table instead of buying a
hosted flag service.

## Rationale

We need about twenty flags, and a hosted service would add a network call to
every request.

## Consequences

There is no percentage rollout until somebody builds it.
