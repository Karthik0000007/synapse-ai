# ADR-0202 Cache strategy / キャッシュ方針

> 架空のデータ / synthetic

Date: 2024-04-22

## 決定 / Decision

The estimate API caches each result for five minutes.
お届け予定の計算結果は5分間だけ保持する。

## 理由 / Rationale

道路の混雑状況は5分単位でしか更新されないため、それより短くしても精度は上がらない。
Longer values were tested, but customers noticed estimates that were out of date.
