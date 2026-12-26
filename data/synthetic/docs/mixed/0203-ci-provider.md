# ADR-0203 CI provider / CI環境の選定

> 架空のデータ / synthetic

Date: 2023-05-15
Status: superseded by ADR-0206

## 決定 / Decision

CI jobs run on our own self-hosted runners in the Tokyo office.
東京オフィスに置いた自前のサーバーでCIを実行する。

## 理由 / Rationale

社内ネットワークからしか接続できない検証環境を使うためである。
The hosted option could not reach that environment at the time.
