# ADR-0103 Container platform

> 架空のデータ / synthetic

Date: 2023-01-30

## Context

Three engineers run all of our infrastructure.

## Decision

All services run on a managed container platform.

## Alternatives

Self-hosted Kubernetes was rejected because nobody could be on call for it.

## Rationale

The team is too small to operate a cluster as well as the product.
