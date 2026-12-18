# クラウド構築の参考設計：Workers・D1・MCP

このガイドは、[ローカル教材](build-local.md)で見る「未決定 → 青 → 緑」を、読者自身の隔離されたクラウド環境で再現するための設計と検収手順です。この公開ガイドに**配備可能なWorker、認証サーバー、MCPクライアント設定、日次実行サービスは含まれていません**。以下のSQL、設定、入出力は新しく書いた教材用の例で、非公開システムの構成・接続契約を転用したものではありません。クラウドへの配備、認証付き通信、同時実行およびフェイルオーバーは今回未検証です。まずは通信不要のローカル教材で振る舞いを確かめてください。

## 1. 使う技術と、続行する条件

| 技術 | 役割 | それだけではできないこと |
| --- | --- | --- |
| MCP（Model Context Protocol） | AIクライアントが、入力形式の決まったツールを呼ぶ窓口 | 発言の意味の確定、本人であることの立証、保存の成功保証 |
| Cloudflare Workers | ツールの入力・認証・各操作の許可を検証し、必要なDB処理を呼ぶ | 自然言語の推定が正しいかの判断 |
| Cloudflare D1 | 出典、候補・確定の状態、現行版、保存結果を永続化 | 自動の意味矛盾検出、本人の意思決定 |
| 読者の認証基盤 | 正規の利用者を識別し、クライアントへの権限付与と取り消しを扱う | レコード単位のアクセス制御や訂正承認をアプリに代わって判断すること |

**前提**：Wranglerを実行できるNode.js環境、読者のテスト用Cloudflareアカウントまたは明確に分離した作業領域、選んだ通信・認可仕様に対応するMCPクライアント、利用を許可された認証基盤。テストではこのページの架空例以外を使いません。利用予定のバージョンと依存関係は固定し、アカウントのプランと上限・費用を開始時に確認します。Workersのリクエスト・CPUと、D1の行読取り・書込み・ストレージは別の計測項目です。認証基盤など別サービスにも条件や費用があり、無料で動くとは保証しません。上限で処理が止まったら書込みを重ねず、下の照合手順へ戻ります。[Workersの料金](https://developers.cloudflare.com/workers/platform/pricing/) ／ [D1の料金](https://developers.cloudflare.com/d1/platform/pricing/) ／ [D1の上限](https://developers.cloudflare.com/d1/platform/limits/)

成功の目印は「認証済みの利用者が、別の利用者や本番のデータに届かない隔離環境で、決定と候補を読み分けられること」。準備者がクラウドを配備したこと、無認証で呼べること、ClaudeやChatGPTなど特定の製品からアクセスできることを本ガイドの合格とはしません。

## 2. 本番から隔離した領域を用意する

- テスト専用Worker・D1・認証クライアントを新規に分け、構成を手元で確認します。同じテーブルに「テスト」フラグを立てるだけでは分離になりません。既存のDB、KV、秘密、定期起動設定を流用しません。Version URLは設定済みリソースを引き継ぐことがあるため、URLが別というだけで分離と判断しません。[Version URLs](https://developers.cloudflare.com/workers/versions-and-deployments/version-urls/)
- 認証と権限検証が完成するまでは、ループバックに限ったローカル実行または自分の試験プロセス内で検証します。公開ルートやプレビューを無認証で有効化しません。プレビュー・別経路にも同じ認証ポリシーがかかるかを確認します。
- テスト用D1を作る場合は、読者が対象アカウントと操作権限を確認した上で [D1の公式手順](https://developers.cloudflare.com/d1/get-started/) に従います。次節の `schema.sql` をローカルで機械検証するところまでは、既存DBに対してリモート操作する必要はありません。

## 3. データ定義と接続の最小例

この構成の検収用に新しいプロジェクト内へ **読者が** 作る `wrangler.jsonc` の断片です。`REPLACE_WITH_TEST_DATABASE_ID` は実値ではありません。実設定や秘密はGitに入れません。この断片だけではWorkerは起動しません。SDKの依存、エントリーファイルと認証、ツール実装が別途必要です。

```jsonc
{
  "name": "lamp-memory-lab",
  "main": "src/index.ts",
  "compatibility_date": "2026-12-18",
  "workers_dev": false,
  "preview_urls": false,
  "d1_databases": [{
    "binding": "LAB_DB",
    "database_name": "lamp-memory-lab",
    "database_id": "REPLACE_WITH_TEST_DATABASE_ID"
  }]
}
```

設定からWorkerへ渡される `env.LAB_DB` が「バインディング」、つまりWorkerから使う専用のDB参照です。接続文字列をツール入力に渡しません。ローカルでは専用設定を使い、次の操作例にリモート用のフラグを足さないでください。DB名・バインディング・構成ファイルが違うまま起動すると、動作確認済みの空DBとは別のDBを見ることがあります。[Wrangler設定](https://developers.cloudflare.com/workers/wrangler/configuration/) ／ [D1 CLI](https://developers.cloudflare.com/d1/cli-commands/)

```sh
npx wrangler d1 execute lamp-memory-lab --local --file=./schema.sql
npx wrangler d1 execute lamp-memory-lab --local --command="SELECT name FROM sqlite_schema WHERE type='table' AND name LIKE 'lamp_%' ORDER BY name"
```

最初の成功条件は次の4表が**ローカル**に見え、まだレコードがないことです。既に使っている環境への再適用はせず、専用の新しい作業領域から始めます。

```sql
CREATE TABLE lamp_source (
  owner_key TEXT NOT NULL,
  source_key TEXT NOT NULL,
  evidence_kind TEXT NOT NULL CHECK (
    evidence_kind IN ('owner_statement', 'ai_inference', 'reference')
  ),
  excerpt TEXT NOT NULL CHECK (length(excerpt) BETWEEN 1 AND 240),
  observed_at TEXT NOT NULL,
  review_state TEXT NOT NULL DEFAULT 'pending'
    CHECK (review_state IN ('pending', 'reviewed')),
  PRIMARY KEY (owner_key, source_key)
);

CREATE TABLE lamp_revision (
  owner_key TEXT NOT NULL,
  subject_key TEXT NOT NULL,
  revision INTEGER NOT NULL CHECK (revision >= 1),
  color TEXT NOT NULL CHECK (color IN ('blue', 'green')),
  source_key TEXT NOT NULL,
  committed_at TEXT NOT NULL,
  PRIMARY KEY (owner_key, subject_key, revision),
  FOREIGN KEY (owner_key, source_key)
    REFERENCES lamp_source(owner_key, source_key)
);

CREATE TABLE lamp_candidate (
  owner_key TEXT NOT NULL,
  subject_key TEXT NOT NULL,
  source_key TEXT NOT NULL,
  color TEXT NOT NULL CHECK (color IN ('blue', 'green')),
  disposition TEXT NOT NULL CHECK (
    disposition IN ('trial_interest', 'candidate', 'needs_review')
  ),
  PRIMARY KEY (owner_key, subject_key, source_key),
  FOREIGN KEY (owner_key, source_key)
    REFERENCES lamp_source(owner_key, source_key)
);

CREATE TABLE lamp_receipt (
  owner_key TEXT NOT NULL,
  operation_id TEXT NOT NULL,
  payload_fingerprint TEXT NOT NULL,
  result_json TEXT NOT NULL,
  PRIMARY KEY (owner_key, operation_id)
);
```

この例では、**明示的な決定だけ**を `lamp_revision` に追記し、対象の最大版を現行値とします。版1の青は、版2の緑が作られた後も履歴として残ります。検討中の色は別表、日次整理の状態は出典側、通信結果の照合は受付票側です。出典の `pending` は「追加整理待ち」であって、決定が無効または未保存という意味ではありません。SQLは型・参照先・一意性の一部しか保証しません。発言の意味、権限、期待版の妥当性はWorkerとトランザクション内の前提チェックが担当します。たとえば認証済み本人が「試したい」と言うのと、本人が「その色に決めた」と言うのは別の操作です。前者を決定用の書込みに渡しません。

現行値の取得時は、サーバーが認証結果から得た `ownerKey` を用い、モデルが渡したIDを信用しません。次はWorker内で使うSQL呼出し断片で、HTTPルートへの組込み例ではありません。

```ts
const current = await env.LAB_DB.prepare(
  "SELECT color, revision, source_key FROM lamp_revision " +
  "WHERE owner_key = ? AND subject_key = ? ORDER BY revision DESC LIMIT 1"
).bind(ownerKey, subjectKey).first();
```

信頼できない入力は `bind()` で値として渡します。列・表・並び順・クエリ自体を利用者やモデルに指定させません。書込みでは、**同一のコミットに、期待版・操作IDの競合条件、出典、版または候補、受付結果を入れる**必要があります。D1の `batch()` は、文の失敗などでコミットできなかった場合に全体を取り消します。ただし条件付き `UPDATE` の変更行数が0でも、それだけではバッチ失敗になりません。条件を破ったらDB上で確実に失敗する設計にするか、単一文で条件と更新を一体化し、失敗時に残りが保存されないことを実測します。Workerで現在版を一度読むだけでは競合を防げません。[D1のバッチと戻り値](https://developers.cloudflare.com/d1/worker-api/d1-database/) ／ [D1で使えるSQL](https://developers.cloudflare.com/d1/sql-api/sql-statements/)

## 4. 認証、操作権限、利用者の分離

Cloudflareの [認証付きリモートMCPの手順](https://developers.cloudflare.com/agents/model-context-protocol/guides/securing-mcp-server/) と、選定した版の [MCP認可仕様](https://modelcontextprotocol.io/specification/2026-07-28/basic/authorization) を出発点にします。公開運用はここで選んだ対応SDK・クライアント・認証基盤の組み合わせで試験するまで行いません。仕様には世代差があるので、一方のサンプルを他方の世代にそのまま移しません。[MCP仕様の世代差](https://blog.modelcontextprotocol.io/posts/2026-07-28/)

| 検査位置 | 最小条件 | 不合格の例 |
| --- | --- | --- |
| ネットワーク入口 | TLS、選択したプロトコルの要求検証、未認証・失効・別リソース用のトークンを拒否 | URLを知っているだけで読み書きできる |
| 利用者の同定 | 検証済みの発行元と主体からサーバー側で利用者を決定する | 会話本文や引数に「私は本人」と書くだけで別の領域に届く |
| 操作の許可 | 読取り、候補の提出、確定・訂正、整理を別の操作権限にする。確定・訂正には対象・色・期待版に結び付く本人確認を別途要求する | 読取り権限だけで書ける／候補の作成権限で確定できる |
| データの境界 | すべての検索・書込・受付票照合を認証で確定した利用者の空間に限定する。利用者をまたぐIDや参照を拒否する | 同じ対象IDを持つ別利用者へ読み書きできる |
| 記録・監視 | 記録には処理種別、結果、件数など必要最小限だけ。本文、トークン、秘密、認証ヘッダーを出さない | 問い合わせ内容がプレビュー、ログ、監視先にそのまま残る |

単一利用者の試験が終わるまでは別の利用者を追加しません。複数利用者に広げるなら、別のテスト主体で同じ対象名を作り、値・履歴・操作結果が互いに混ざらないことを確認します。単に接続時にサインインできたことと、そのツールの操作やそのレコードへのアクセスが許されることは別です。クライアントから受け取ったアクセストークンを別の下流サービスへ流用しません。認証・認可に失敗しても、非公式経路、認証のない別ルート、権限の広いアカウントに切り替えません。

## 5. 保存・参照・整理の契約を決める

下記は **MCPツールの引数と結果のアプリ側の例**です。JSON-RPCの通信例ではなく、この名前のツールが既に使えるわけでもありません。各ツールにJSON Schemaを付け、列挙値、必須項目、個数・文字数の上限、余分な項目の拒否を定めます。HTTP／MCPのエラーと、アプリの項目（候補、競合、未決定）も区別します。

| ツール例 | 引数例 | 結果例と使用条件 |
| --- | --- | --- |
| `lab_record_interest` | `{"operationId":"demo-op-01","subject":"standby-lamp","color":"blue"}` | `{"status":"recorded","disposition":"trial_interest"}`。記録するが決定版は作らない |
| `lab_read_current` | `{"subject":"standby-lamp"}` | 決定なしなら `{"status":"undecided"}`。決定ありなら色・版・出典の最小情報。候補で穴埋めしない |
| `lab_confirm_color` | `{"operationId":"demo-op-02","subject":"standby-lamp","color":"blue","expectedRevision":0}` | 本人の明示確認、対象権限、期待版を検査し `{"status":"recorded","revision":1}`。確認を証明する情報はモデルからの自己申告ではなくアプリが認証済み経路から受け取る |
| `lab_review_pending` | `{"limit":3,"dryRun":true}` | `{"examined":1,"proposed":1,"changed":0}` など。予定件数で打ち切り、候補の昇格は行わない。運用で記録する場合は承認・対象・版の検査と結果照合が別途必要 |
| `lab_read_receipt` | `{"operationId":"demo-op-02"}` | その利用者に分離された既存結果、なければ「現在確認できない」。不明時に新IDで書き直さない |

操作IDは、その利用者と照合できるように固定し、同じ用途・対象・色・期待版を正規化して計算した入力の指紋と対にします。同じIDで同じ入力なら元の受付結果を確認でき、違う入力なら競合で、どちらも新規記録しません。再試行を許可する場合の話であり、応答欠落時に自動再送する指示ではありません。操作IDの一致だけで他者の受付票は読めません。必要な主体・対象・版を共有する読取りで鮮度を確認し、読み取りレプリカを採用するなら追随遅延とセッションの一貫性を別途検証します。[D1の読取りレプリカ](https://developers.cloudflare.com/d1/best-practices/read-replication/)

## 6. 架空データだけで受け入れを確認する

| 順 | 入力と操作 | 成功の見分け方 | 想定外なら |
| --- | --- | --- | --- |
| 1 | 「青も試したい」を意向として記録し、直後に参照 | 意向を参照できるが決定色は未決定 | 出典と現行版を分けて検索しているか確認 |
| 2 | 本人確認を得たうえで青を確定、同じ対象を読み戻す | 青・版1・出典が一致。日次前でも読める | 日次待ちを成功条件にしていないか、別利用者やDBを見ていないか確認 |
| 3 | 緑と書いた資料を候補として保存。日次相当の整理を模擬実行 | 食い違いは要確認、現行色は青のまま | 整理が新しい決定版を書いていないか確認 |
| 4 | 本人が版1を対象に緑へ訂正。続けて古い版1を対象に別の訂正 | 緑は版2。青は履歴のみ。古い更新は拒否、版2は変わらない | 最新版の判定をWorkerの事前チェックだけに頼っていないか確認 |
| 5 | 書込み後に応答のみ受け取れない状態を試験側で想定し、受付票を読む。同一・別内容の再送は隔離テストでだけ比較 | 応答欠落を直後に成功扱いしない。受付票で照合でき、同じIDで版や履歴が増えない。異なる内容は拒否 | 通信結果とコミット結果を分け、受付票と対象版を照合 |
| 6 | 未認証・読取りのみ・別主体の3条件で許されない操作を試す | すべて拒否され、本文・結果・データ変更が漏れない | 即停止。ルート、権限の判定、所有者を照合してから再試験 |

まず仕様とローカル入力でこの順序が再現できることを確認します。読者が遠隔環境を採用する場合に限り、固定した対応SDKと認証付き入口で同じ順を行います。リモートで合格と呼べるのは、試行日・版・テスト領域・入力・結果・再現条件を記録し、拒否や競合時にDBが無変更であることを照合した場合だけです。試験が通っても本番の認証、可用性、自然言語理解は別の検証対象です。

## 7. 障害時と後片付け

- **拒否・競合**：権限を広げずに状態と期待版を読み直します。「古い版だったので適当な版でやり直す」は行いません。
- **応答不明・上限到達**：成功・失敗を断定しません。同じ利用者・同じ操作IDで受付票と現在版を確認し、結果が分からなければ保留。ログには機微な値を残さず、再送の判断を記録します。
- **片付け**：認証クライアントのテスト用許可を外し、テスト用の入口と定期起動があれば止めます。残ったWorker・D1・認証資源を一覧で確認し、テストと証明できるものだけを所有者が確認して撤去します。Gitのコミットを戻してもD1の行は戻りません。[D1のTime Travelとバックアップ](https://developers.cloudflare.com/d1/reference/time-travel/) は適用対象と保存期間を読者が確認し、別の安全な環境で復元を試すための資料です。

**この公開ガイドに含めない実装**：認証サーバーとアクセストークン管理、Workerの入力検証・主体境界・単一コミット処理、MCPサーバーのツール登録、アプリの本人確認画面・監査・消去の仕様、日次の実行基盤、費用と障害時の監視。これらが必要な場合は、[設計判断](decisions.md)と[検証範囲](verification.md)を参照し、まずテストを足してください。既存サービスへの導入や配備の可否を、この教材の動作だけで決めないでください。
