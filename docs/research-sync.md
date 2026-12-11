# GitHubで編集し、PR承認後にCodexがサービスへ反映する

共通データの編集、反映内容の承認、ブラウザでの保存、結果の記録を分けます。
承認は **Botが作成する反映PRに本人がApproveを付けてマージする** 方法です。
経歴・所属・研究費を含めました。各サービスの更新API、self-hosted runner、追加のOpenAI APIキーは不要です。
ActionsからこのチャットのCodexを自動起動する機能は実装していません。承認後にCodexへ反映PRのURLを渡します。

```mermaid
flowchart TD
    A[GitHubの共通データを編集・マージ] --> B[Actions: 検証と差分計画]
    B -->|現状不明・必須値不足| C[Codex: 本人の画面を読み取り、観測値を記録]
    C --> D[観測値・不足データをPRで更新]
    D --> B
    B -->|具体的な変更あり| E[Botが反映用のdraft PRを作成]
    E --> F[本人: Ready for review → Approve → Merge]
    F --> G[Actions: 承認者・head SHA・対象データを検証]
    G --> H[Codex: 承認済み内容と実画面を再照合して反映]
    H --> I[保存後の確認・結果記録PR]
```

## 基準データと対象範囲

| ファイル | 内容 |
| --- | --- |
| `data/publications.json` | 論文等24件。既存23件にresearchmapとORCIDの双方にあったVRST論文を統合。学位論文3件は除外済み |
| `data/profile.json` | 職歴9件、所属表示11件、研究費9件、学歴4件、学位等4件、所属学会2件、委員歴5件、受賞7件、担当科目5件、講演／ポスター4件、ソフトウェア1件。研究データは空の編集可能な一覧 |
| `sync/state.json` | 実画面で確認した既存値・外部ID・確認日時・証跡 |
| `.github/sync/policy.json` | 本人のGitHub名と反映先アカウント |

反映先は `https://researchmap.jp/getpa` と `https://orcid.org/0009-0004-9912-6283`。
現在の職歴・所属表示とCVの該当欄は、構造化データから再生成できます。
共通データの移行前後でサイトの既存内容が一致することを確認しています。
学位論文の削除を取り消さず、CVの学歴欄はそのまま残します。

`profile`の移行件数には、サイト表示を保存するために取り込んだ委員活動・所属学会・匿名の勤務先に関する登録イベントも含みます。
所属学会・委員歴はそれぞれ独立した配列へ移し、所属表示は `activity_ref` で参照します。匿名の勤務先の登録イベントは `export_enabled: false` を維持します。
研究室所属の情報はresearchmapの経歴等として管理できますが、ORCIDの雇用には自動変換しません。
同じ現職を経歴と所属で参照する場合は `career_ref` で共有し、ORCIDへの二重登録を避けます。

## 日常の編集

```sh
python3 scripts/publications.py site
python3 scripts/research_profile.py site
python3 scripts/research_sync.py validate
python3 -m unittest discover -s tests -v
```

共通データと再生成したMarkdownを、通常のデータ編集PRでマージします。
`site --check` によって手書きページとの食い違いをCIで検出します。
本人のデータ編集PRを本人がマージしたことだけを、外部サービスへの書き込み承認とは扱いません。

profileの主な編集項目:

| 項目 | 内容 |
| --- | --- |
| `organization`, `department`, `role` | 機関・部署・職名。`ja` / `en` の表記を管理 |
| `start_date`, `end_date`, `ongoing` | YYYY / YYYY-MM / YYYY-MM-DD。継続中はend_date=null、ongoing=true |
| `kind` | employment / research-affiliation / service / membership / registration-event / funding |
| `career_ref` | 同じ現職の職歴レコードID。共有項目を重複入力しない |
| `organization_address` | ORCID新規登録で必要な所在地。例 `{"city":"確認した都市","country":"JP"}` |
| `title`, `program`, `grant_number` | 研究課題名・制度・課題番号。不明な番号は空欄 |
| `participation`, `principal_investigator` | 代表／分担等と代表者。ORCIDの手入力画面で対応しないものは確認用の文脈として保持 |
| `funding_type` | ORCID用: grant / award / contract / salary-award。未確認はnull |
| `amount`, `currency` | 確認した金額と通貨。未入力の金額で外部の金額を消さない |
| `visibility` | public / limited / private。両サービスで公開範囲の意味が違うため画面で確認 |
| `export_enabled` | 該当区分の外部反映候補に含めるか |
| `notes` | 確認事項。サービスの自由記述欄へ自動で転記するものではない |
| `site` | 移行前の表示を保持するための情報。通常は変更不要 |

`overview.affiliation_ids` はトップページに表示する所属の一覧です。
日英表記を変更した場合は、両方の表記の整合も確認します。
ORCIDの機関・職名等は現在は和文の表示値を優先し、researchmapには日英の値を渡します。
金額・所在地・英訳・職階等を推測して埋める処理はありません。
新規ORCID雇用・研究費の必須値が足りない場合は、具体的な反映操作に進めず確認待ちにします。

## 初回の現状確認

`sync/state.json` の初期状態は空です。未確認を未登録と見なさないため、初回は実画面の確認が必要です。
Actionsは現状未確認の一覧をartifactに出し、反映候補が0件なら無意味な承認PRを作りません。
Codexに「共通データとresearchmap・ORCIDの現在の登録内容を読み取りで照合して」と依頼します。
本人のアカウントと各項目・登録元・公開範囲を確認し、以下の形式で観測値を作ります。

```json
{
  "observations": {
    "orcid:employment:waseda-research-associate": {
      "status": "found",
      "account": "0009-0004-9912-6283",
      "remote_id": "実際のput-code",
      "observed_at": "実際の確認日時（ISO 8601、タイムゾーン付き）",
      "evidence": "確認した画面URL・登録元・確認内容への参照",
      "before": {"organization": "画面で確認した機関名"}
    }
  }
}
```

実際のbeforeには、表示されている管理対象の値を記録します。上の不完全な例を実データとして使用しません。
未登録を本人の全項目（非公開項目も含む）で確認できた場合だけ `status: absent` とし、before・remote_idを省略します。
論文のキーは `orcid:work:<id>` / `researchmap:published_papers:<id>` 等、研究費は `orcid:funding:<id>` 等です。
ORCIDの公開APIだけでは非公開項目がないことを確認できないため、追加判定の根拠にしません。
公開リポジトリへコミットする観測値は、管理する公開情報と外部ID等だけに絞ります。

```sh
python3 scripts/research_sync.py observe --input build/live-observations.json
```

生成された `build/observed-state.json` を確認して `sync/state.json` として更新するPRを作ります。
確認から7日以上経過した観測値は再確認を要求します。
研究期間や所属にサイトと外部の食い違いがあれば、その値をPRに提示して判断します。

## Actionsによる反映PRの生成・承認

`Prepare researcher sync PR` はmasterの共通データ・観測値の更新時、または手動実行で動きます。
Botが `codex/research-sync-<hash>` ブランチへ次の2ファイルだけをコミットし、draft PRを作成します。

- `sync/pending/request.json`: 対象アカウント、追加／修正、外部ID、変更前後、データの指紋
- `sync/pending/review.md`: 本人が確認する差分と確認事項

GitHubではPR作成者は自分のPRをApproveできないため、Botが反映PRを作成する設計です。
本人は内容を確認し、Ready for reviewにしてApprove・Mergeします。
この承認はrequest.jsonの具体的なoperationsだけを対象とし、blocked項目・削除・強制マージを含みません。

`Prepare approved browser handoff` はマージ後に以下を確認します。

- 作成者が所定のBot、同じリポジトリのdefault branch向けPRであること
- 変更ファイルが生成された2ファイルだけであること
- 最新の有効な本人のApproveが、PRの最後のhead SHAに対するものであること
- 承認したheadのrequest.jsonと、現在の共通データ・観測値・ポリシーが一致すること

古いコミットへの承認、却下・取り消された承認、本人以外の承認では反映用handoffを生成しません。
ワークフローはdefault branchのコードだけを実行し、未マージPRのコードを権限付きで実行しません。
承認後にデータが変われば、新しい反映PRと承認が必要です。

## Codexによるブラウザ反映

承認・マージしたPRのURLをCodexに渡し、「この承認済みPRを反映して」と依頼します。
[ブラウザ反映の手順](../.github/prompts/research-sync-browser.md)に従い、GitHubから承認の根拠を再取得して検証します。
同じ範囲の保存についてチャットで承認を取り直す必要はありません。

各項目の保存直前に実画面と承認済みbeforeを比較し、変化・重複・編集権限不足があればその項目を止めます。
追加は既存項目がないことを確認して行い、修正は同じ外部IDの項目を編集します。
ORCIDの登録済み項目へのBibTeX再取り込みは更新パッチとして使用しません。
researchmapの「現在の所属」と「経歴」を区別し、所属の更新を経歴欄の追加だけで済ませません。
ORCID研究費のprogramはFunding subtypeに対応し、代表／分担など画面で直接扱えない文脈は勝手に別欄へ転記しません。
UIで扱えない項目があれば、対応できた値と未対応の値を分けて報告します。

ログイン・MFA・CAPTCHAが必要なら、本人によるブラウザ操作が必要です。
ActionsからCodex Desktopのブラウザを直接呼び出したり、ログイン情報をGitHubへ保存したりする設定は不要です。

保存後の値を確認し、成功した項目だけをverifiedとします。
結果JSONを `record-result` で検証し、出力のstateとreceiptを結果記録PRにします。
失敗・未対応分は成功扱いにせず、次回の反映計画に残します。

## GitHub側で有効化する際の設定と検証状況

この実装をdefault branchへマージするとワークフローを利用できます。
Settings → Actions → Generalで、ActionsがPRを作成できる設定が必要です。
初回実行では `GitHub Actions is not permitted to create or approve pull requests` を確認しました。
同画面のWorkflow permissionsにある `Allow GitHub Actions to create and approve pull requests` を有効にしてから、失敗したPrepareワークフローを再実行します。
このワークフロー自身が本人の代わりにApproveすることはありません。途中で作成したブランチは、内容が同じ計画であることを確認して再利用します。
本人レビューの要件をGitHubのマージ操作でも強制したい場合は、branch protection/rulesetでrequired reviewと古い承認の取り消しを設定します。
設定がなくても、この実装のhandoff検証は本人の最新版Approveを必須とします。

ローカルではデータ検証、サイト再生成一致、PR承認の正常／異常系、部分成功の結果記録をテストしています。
GitHub上のBot PR作成・イベント連携と、実アカウントへの初回取り込みは未実施です。
初回は現状確認と少数の承認対象で、画面の対応を確認してから運用します。

## 追加済みの項目と対応範囲

| 項目 | 主な対応先・検討事項 |
| --- | --- |
| 学歴・取得学位 | researchmap学歴／学位、ORCID Education。学位論文を業績へ再追加することとは別に管理 |
| 所属学会 | researchmap所属学協会、ORCID Membership |
| 委員歴・学会運営 | researchmap委員歴／学術貢献、ORCID Service・Invited position等。区分を確認 |
| 受賞・奨学金 | researchmap受賞、ORCID Distinction／Funding。賞と研究資金を区別 |
| 講演・ポスター | researchmap講演・口頭発表、ORCID Works。会議録論文との重複を避ける |
| 研究データ・ソフトウェア | researchmap研究データ／Works、ORCID Works。DOI・版・公開先を管理 |
| 担当経験のある科目（授業） | researchmap担当科目。ORCIDには直接対応する科目欄がないため、架空の業績や雇用を作って代替しない |

上の項目は共通データで編集・出力できます。実データのない研究データは空一覧のままとし、サンプルを本人の業績として登録しません。
講演用のテンプレート例4件は実績から除き、実際にサイトで示されていたポスター3件とTEDxの登壇1件を管理します。
学位は在籍期間と授与日を分け、博士課程退学（2025年3月）と博士取得（2026年12月）を、継続在籍だったように結合しません。
修士・学士・準学士は対応する教育歴へ学位／称号として結び付け、ORCIDに同じ教育歴を二重登録しません。
ソフトウェアはCircuitJs/WebIOPiへの本人の改変部分として記載し、上流全体の単独著作を主張しません。

## 初期統合と初回反映

今回の初回マージ・反映は、ユーザーの「現状のデータをマージして、初期状態として各サービスに反映させたい」という明示依頼に基づきます。
将来の継続更新は上記の本人によるPR承認を使用します。この初回依頼をGitHubのApproveレビューと偽って記録しません。
公開APIから既存項目を読み取る `scripts/research_import.py` を追加しました。公開データにない項目を未登録とは判定せず、本人のログイン画面で追加前に再確認します。
登録元が他組織の項目、外部で値が変わった項目、対応するUIがない項目は、既存情報を壊さず保留理由を記録します。
日付は本人の回答により、科研費スタート支援2025年7月・基盤研究(A)2024年4月、豊橋技科大研究員2025年5月に統一しました。
取得できた根拠と初期計画は `sync/initialization/`、成功・未完了の結果は別の結果記録として管理します。

公式仕様（確認日2026-12-11）:

- [GitHubのレビュー承認と自己承認の制約](https://docs.github.com/en/pull-requests/how-tos/review-pull-requests/approving-a-pull-request-with-required-reviews)
- [researchmapの現所属・学位](https://guide.researchmap.jp/index.php/Researchmap利用者マニュアル/研究者用/登録、更新/基本情報/所属・学位の登録)
- [researchmapの対象データ項目](https://researchmap.jp/public/researcher/cv)
- [ORCIDの研究費登録と必須項目](https://support.orcid.org/hc/en-us/articles/360006897214-Add-funding-information-to-your-ORCID-record)
- [ORCIDの所属学会・活動等の登録](https://support.orcid.org/hc/en-us/articles/360008897694-Add-professional-activities-to-your-ORCID-record)
