# Demo script / デモ台本

About four minutes. The Japanese text was written by an AI model and **has not been reviewed by a fluent speaker yet**. 日本語はAIが作成したもので、まだ母語話者の確認を受けていません。

## Preparation / 準備
```sh
# .env: SYNAPSE_LLM_PROVIDER=fake   (a scripted model: no key, same result every time)
#       SYNAPSE_DEMO_PASSWORD=<12 characters or more>
make up
make demo
make extract REPO=synthetic/hayate-bin
```
Open two browser windows: `reviewer@demo.synapse.example` and `member@demo.synapse.example`. Say clearly that the company is fictional and that the model is scripted. With a real provider, set its name instead of `fake`.

## 1. The problem / 課題 (30 s)
> 一年前の設計判断について、「なぜこうしたのか」に答えられないことがあります。理由は、日本語と英語のさまざまな文書に分かれて残っています。AIに聞くと、もっともらしい理由を作ってしまうこともあります。Synapseは、根拠となる原文を必ず示します。

> A year later, nobody can say why a decision was made. The reasons are spread over documents in two languages, and an AI happily invents the missing ones. Synapse always shows the original passage.

## 2. A person reviews / 人が確認する (60 s)
Reviewer → レビュー待ち → 「監査ログの保存先にMongoDBを採用」 → 承認する. Then 「監査ログの保存先をPostgreSQLへ移行」 → 承認する → 「置き換えを承認」.

> AIが文書から意思決定を読み取りました。黄色の部分が原文の引用です。原文にない引用は、プログラムが自動的に取り除きます。最後に承認するのは人です。

> The model proposed this decision. The yellow part is a word-for-word quote, checked by the program. A person approves it.

## 3. A question / 質問する (60 s)
Member → 質問する → 「監査ログの保存先をPostgreSQLへ移行した理由は何ですか。」 → select [1].

> 回答の一文ごとに、「文書に明記」か「AIによる推定」かを表示します。番号を選ぶと、根拠となる原文に移動します。

> Every sentence is labelled as documented or inferred, and leads to its source.

## 4. No evidence, no answer / 根拠がなければ答えない (30 s)
Ask something the documents do not contain, for example 「zzqx qwfp」.

> 根拠が見つからないときは、推測で答えず、「根拠不足」と伝えます。

> Without evidence it says so. It does not guess.

## 5. Access / アクセス制御 (40 s)
Reviewer or administrator → 根拠資料 → a document marked 閲覧制限あり. Copy its address into the member's window: not found.

> 閲覧権限のない文書は、存在することも分かりません。この制御はデータベースで行っているので、AIに渡される前に適用されます。

> A person without access cannot even learn that the document exists. The database enforces it, before any text reaches the model.

## 6. Close / まとめ (20 s)
> 評価の結果は、達成できなかった目標も含めて公開しています。

> The evaluation report includes the targets that were not met.
