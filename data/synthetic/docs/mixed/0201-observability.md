# ADR-0201 Observability stack / 可観測性の基盤

> 架空のデータ / synthetic

Date: 2024-03-11

## 決定 / Decision

We will instrument every service with OpenTelemetry.
トレースの標準としてOpenTelemetryを全サービスに導入する。

## 理由 / Rationale

ベンダーを変更しても、計測コードを書き直さずに済むためである。
We compared two vendors, and both accept the same format without any change on our side.
