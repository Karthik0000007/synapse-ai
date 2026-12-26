# ADR-0106 Secret storage

> 架空のデータ / synthetic

Date: 2024-05-27

## Context

In May 2024 a staging key was committed to a repository.

## Decision

All secrets move from environment files to a managed vault.

## Rationale

A vault records who read a secret and lets us rotate it without a deployment.
