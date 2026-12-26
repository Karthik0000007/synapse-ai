# ADR-0206 Hosted CI / CI環境の移行

> 架空のデータ / synthetic

Date: 2025-01-13
この決定はADR-0203を置き換える。 This supersedes ADR-0203.

## 決定 / Decision

We move all CI jobs from the office servers to hosted runners.
CIの実行環境を、オフィスのサーバーからクラウドへ移す。

## 理由 / Rationale

オフィスの計画停電のたびに、開発が丸一日止まっていた。
The test environment is now reachable from the cloud as well.
