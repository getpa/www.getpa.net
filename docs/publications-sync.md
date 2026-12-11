# 業績をGitHubで管理し、サイト・researchmap・ORCIDへ反映する

現在の承認・反映の正式な手順は[PR承認とCodexブラウザ反映](research-sync.md)です。
以下は業績のデータ形式・ローカル出力ツールの補助資料です。JSONファイルへの承認者名の手入力をPR承認の代わりには使用しません。

基準データは `data/publications.json`。ZoteroやPaperpileの導入・連携は不要です。
既存サイト23件（和文17件・英文6件）を管理しています。学位論文3件は最新のマージ内容に合わせて業績データ・両サービス向け出力から除外し、CVの学歴欄で扱います。経歴・所属・研究費は別の共通データ `data/profile.json` で管理します。
日常の更新ではこのJSONを編集し、サイトを再生成して両方をコミットします。
スクリプトはPython 3.9以上の標準ライブラリだけで動作します。

## 通常の更新

```sh
python3 scripts/publications.py validate
python3 scripts/publications.py site
python3 scripts/publications.py drafts --out build/drafts-20261211
python3 scripts/publications.py plan --out build/review-20261211
```

`drafts` は未承認の全件候補です。researchmapは1件1CSV、ORCIDは40件以下に分割したUTF-8 BibTeXを生成します。
この全件候補をそのまま再取り込みせず、外部の現状と照合してから承認済みファイルを作ります。
`plan` は `plan.json` と、人が確認する `review.md` を生成します。現状データがなければ全件 `unknown` となります。
出力先は古いファイルの混入を防ぐため、drafts/bundleでは新しいディレクトリを指定してください。

GitHub Actionsはデータ検証・サイトの再生成一致・テストを実行し、候補ファイルをartifactとして保存します。
外部サービスに自動で書き込む処理はありません。自分のサイトの公開は従来のGitHub Pagesの運用を使用します。

## データの編集

| 項目 | 意味 |
| --- | --- |
| `id` | リポジトリ内の固定ID。タイトルを修正しても変更しない |
| `title`, `language` | 原題と `ja` / `en`。和文を英訳せずそのまま出力 |
| `authors` | 掲載順の著者名配列。原著の表記を使用 |
| `type` | journal-article / conference-paper / preprint / master-thesis / bachelor-thesis |
| `publication_date` | 確認できた精度で YYYY / YYYY-MM / YYYY-MM-DD |
| `venue`, `volume`, `issue`, `pages` | 掲載誌・巻・号・ページ。ページは例 `47--60` |
| `doi`, `url` | DOI本体・本文等へのURL。不明なら空文字または省略 |
| `researchmap.category` | `published_papers` または `misc` |
| `researchmap.publishing_type` | researchmap公式コード。初期移行時の推定は要確認 |
| `researchmap.id` | 登録後の業績ID（任意）。IDで更新対象を固定できる |
| `orcid.put_code` | 登録後の項目ID（任意）。複数登録元の項目を特定するため使用 |
| `review_notes` | 発行日・業績区分・in press等の確認事項 |
| `site` | 既存ファイル名・URL・表示用日付・本文・受賞記述等 |
| `legacy_citation` | 移行前の引用文。通常編集しない |

サイトの引用文は、移行時の書誌情報が変わらない限り元の表記を保持します。
タイトル・著者・掲載誌・巻号等を変更した場合は、構造化データから引用文を再生成します。
`site.citation_source_hash` は移行時の指紋なので通常変更しません。
`site.field_order` や `bare_fields` も既存Markdownの再現用です。新しい業績は既存レコードを複製して作成できます。

元のサイトにある1月1日・各月1日を、正確な発行日として断定しないよう、一部は年・年月に落として移行しました。
外部に同じ年・月のより詳しい発行日がある場合、精度を下げる修正は提案しません。
サイトの並べ替え用 `site.date` は別に保持します。正式な発行日が判明した際に必要に応じて両方を変更します。
国際会議・国内大会・プレプリントの区分、in pressの刊行状況は初回反映前に確認します。
本文に手書きしたリンクや説明文は `site.body` で管理します。書誌情報を更新した場合は、本文側の記述も確認してください。

## 外部の現状を取り込む

スナップショット・承認・結果は `build/` に保存します。Gitの対象外で、Jekyllの公開対象からも除外しています。
承認に使用する現状は反映直前に取得してください。自動の定期同期や三者の双方向同期は行いません。

researchmapでは、本人としてエクスポートした、期間・件数で絞っていない「論文」「MISC」のCSVを使用します。

```sh
python3 scripts/publications.py snapshot-researchmap \
  --input build/current-papers.csv build/current-misc.csv \
  --account YOUR_RESEARCHMAP_ID --complete --out build/researchmap-current.json
```

`--complete` は取得した区分の全件があることを確認した場合だけ指定します。
指定しない場合・取得していない区分では、一致しない項目を「未登録」と決めつけません。
ZIPは先にローカルで解凍してください。対象アカウントはエクスポート元の本人IDを指定します。
講演区分など今回扱わない区分に既に同じ業績がある場合は、画面で確認し、共通データの区分を見直してから反映します。

ORCIDは公開APIから現状を取得できます（読み取りのみ）。

```sh
python3 scripts/publications.py fetch-orcid --out build/orcid-current.json
```

公開APIは非公開項目を含まないため、`complete: false` となります。
公開情報と一致する項目の差分は確認できますが、一致しない項目は `unknown` のままです。
本人の画面で非公開・信頼された組織向けの項目も含めて全件確認し、重複がないと確認できた場合にだけ、
このスナップショットを補完して `complete` を `true` にします。公開APIだけを根拠にtrueにはしません。

ORCID v3の各 `/work/{put-code}` の完全なJSONがローカルにある場合は次も使えます。
Works一覧のサマリーJSONやBibTeXは、著者・登録元等の情報が不足するためこのコマンドの入力には使いません。

```sh
python3 scripts/publications.py snapshot-orcid --input build/work-1.json build/work-2.json \
  --out build/orcid-current.json
```

手作業で画面の情報を補完する際のスナップショット形式は次のとおりです。
項目を追加したり外部IDを記録したりしても、外部に書き込むことにはなりません。

```json
{
  "schema_version": 1,
  "service": "orcid",
  "account": "0009-0004-9912-6283",
  "captured_at": "2026-12-11T12:00:00+00:00",
  "complete": false,
  "records": [{
    "remote_id": "123456",
    "fields": {
      "title": "和文の原題",
      "publication_date": "2026",
      "authors": ["著者名"],
      "venue": "掲載誌",
      "doi": "10.1234/example",
      "type": "journal-article"
    },
    "source": {"source-name": {"value": "登録元"}}
  }]
}
```

## 従来のローカル差分出力（PR承認の代替にはしない）

```sh
python3 scripts/publications.py plan \
  --researchmap build/researchmap-current.json --researchmap-account YOUR_RESEARCHMAP_ID \
  --orcid build/orcid-current.json --out build/review-current
```

保存済み外部ID、DOI、正規化したタイトルで照合します。
複数候補・類似タイトル・DOIの不一致・researchmapの区分不一致は `conflict` として止めます。
取得できなかった外部項目は差分で `before: null` と表示し、反映前に現物を確認します。
外部にだけ存在する業績を削除する処理や、空のローカル値で外部項目を消す処理はありません。

本人に `review.md`、対象アカウント、各項目の変更前後、確認事項と公開範囲を提示します。
本人が具体的な対象を承認した後、その発言・日時等を根拠として次のJSONを作ります。
これは作業記録です。JSONに名前を記入すること自体が本人認証や承認の代わりになるわけではありません。
エージェントは包括的な実装依頼を、個別の外部更新の承認として扱いません。

```json
{
  "plan_hash": "plan.jsonのplan_hash",
  "approved_by": "本人",
  "evidence": "本人の承認発言・日時・対象範囲への参照",
  "keys": ["researchmap:2026-jssej-steam", "orcid:2026-jssej-steam"]
}
```

```sh
python3 scripts/publications.py bundle --plan build/review-current/plan.json \
  --approval build/approval.json --out build/approved-current
```

`add` / `update` だけを選択可能です。共通データまたは計画が変わると既存の承認では生成できません。
承認済み出力には計画・承認・各ファイルのSHA-256を保存します。
一部だけ成功した場合は、その成功分だけを結果記録に含めます。

## 承認後の画面操作

researchmapでは、本人の「研究者・業績インポート」で、承認済みCSVを指定します。
「整合性チェック完了後にそのまま更新」は外してチェック結果を確認し、その後インポートします。
追加は `insert/merge`、既存修正は業績ID付き `update/doc` を出力します。
ID指定なしの強制追加・類似データの強制上書きは使用しません。
CSVには分かっている列だけを出力し、既存の日英の他方の情報・OA項目・査読情報・公開範囲等を一律に書き換えません。
OA改修後の列は本人のエクスポートと整合性チェックで最終確認します。実アカウントでの受け入れ検証は別途必要です。

ORCIDでは `Works → Add → Add BibTeX` から `orcid/add-*.bib` の新規分を取り込みます。
既存修正は `orcid/manual-updates.json` を見ながら既存項目を編集します。BibTeXを既存項目への更新パッチとして使用しません。
別組織が登録した項目は本人が直接編集できない場合があるため、その登録元の修正手順を使います。
和文・特殊文字・著者・日付・業績種別・公開範囲を実際の取り込みプレビューと保存後に確認します。
BibTeXで表現できない翻訳題・著者の役割等は今回の自動出力対象外です。
卒論やプレプリント等はBibTeXの型とORCIDの型が一対一ではないため、保存前に適切な種類を選びます。
Public APIの書き込みや非公開エンドポイントの利用は実装していません。

```sh
python3 scripts/publications.py receipt --bundle build/approved-current \
  --keys researchmap:2026-jssej-steam \
  --evidence '画面で確認した結果・業績ID・日時への参照' --out build/result-current.json
```

receiptは操作者による結果記録です。作成しただけで反映済みとは判定しません。
再エクスポート・再取得してplanを作り直し、変更箇所が解消したことを確認します。
初回追加後にresearchmapのID・ORCIDのput-codeを共通データに記録すると、次回の照合が安定します。

## 検証と公式仕様

```sh
python3 scripts/publications.py validate
python3 scripts/publications.py site --check
python3 -m unittest discover -s tests -v
```

確認日: 2026-12-11。

- [researchmap本人用インポート手順](https://guide.researchmap.jp/index.php/Researchmap利用者マニュアル/研究者用/登録、更新/研究者・業績インポート)
- [researchmap仕様書一覧](https://researchmap.jp/public/other-document/specification)
- [CSV項目定義](https://researchmap.jp/outline/v2api/v2CSV.pdf)、[OA改修後の定義](https://researchmap.jp/outline/files/v2CSV_OA.pdf)
- [ORCIDのBibTeXインポート](https://support.orcid.org/hc/en-us/articles/360006894794-Importing-works-from-a-BibTeX-file)
- [ORCID登録済み業績の編集と登録元の制約](https://support.orcid.org/hc/en-us/articles/360006894754-Edit-works)
- [ORCID書き込みAPIと権限](https://info.orcid.org/documentation/api-tutorials/api-tutorial-add-and-update-data-on-an-orcid-record/)
