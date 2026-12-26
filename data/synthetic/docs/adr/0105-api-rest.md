# ADR-0105 Partner API moves to REST

> 架空のデータ / synthetic

Date: 2023-10-16
This decision supersedes ADR-0101.

## Problem

A single expensive query from one partner slowed the API down for everyone.

## Decision

We will replace the GraphQL endpoint with versioned REST resources.

## Rationale

Rate limits per resource are easy to explain, and partners already have REST
clients.
