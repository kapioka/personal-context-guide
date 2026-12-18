# ローカル構築：空のフォルダからデモを試す

[目次](../README.md) ／ [入力データ](../demo/cases.json) ／ [検証結果](verification.md)

デモは標準ライブラリとメモリ内SQLiteだけを使います。ネット接続、APIキー、依存パッケージの導入は不要です。Python 3.11以降を目安とし、[Python公式サイト](https://www.python.org/downloads/)から導入できます。今回の実行確認はLinuxのPython 3.12系のみ。Windows／macOSのコマンドは案内であり実機未確認です。

## 1. 空のフォルダを用意する

ガイドを入手し、空のフォルダに展開します。別の作業場所へコピーする場合は `demo/run.py`、`demo/cases.json`、`demo/test_demo.py` の3ファイルを **demoフォルダ内の並びのまま**置きます。ターミナルでは `demo` 自体ではなく、その一つ上を開きます。

## 2. PythonとSQLiteをチェック

**Windows (PowerShell)**

```powershell
py -3 --version
py -3 -c "import sqlite3; print(sqlite3.sqlite_version)"
py -3 demo/run.py
py -3 -m unittest discover -s demo -p "test_*.py"
```

`py` がなく `python` がPython 3を指す場合は `python` に置き換えます。

**macOS／Linux (シェル)**

```sh
python3 --version
python3 -c "import sqlite3; print(sqlite3.sqlite_version)"
python3 demo/run.py
python3 -m unittest discover -s demo -p "test_*.py"
```

## 3. 出力を読む

行01では `decision` が `undecided`。行03で `blue(v1)`、行04では別資料が緑と書いていても `blue(v1)` のまま。行05の明示訂正で `green(v2)` に変わります。詳細は[全行の出力](verification.md#実行記録)へ。テストは `Ran 11 tests` と `OK` が目印です。所要時間は機器により変わります。

## 困ったときと初期化

| 現象 | 確認 |
|---|---|
| Pythonが見つからない | 公式インストーラーでPython 3を入れ、ターミナルを開き直す |
| `No module named 'sqlite3'` | SQLite付きPythonに変更。サードパーティの同名パッケージで置き換えない |
| `demo/run.py` がない | フォルダの位置と展開結果を確認 |
| `cases.json` が読めない | `run.py` と同じフォルダに配布版があるか確認 |
| テストが0件 | 展開場所と `-s demo -p "test_*.py"` を確認。0件は合格と扱わない |

毎回メモリ内DBから開始し、終了すると履歴は消えます。初期化は再実行だけ。別のDBを消したり、環境変数やファイルへ秘密を書いたりする操作は不要です。Pythonが作るキャッシュを避けたい場合は `python3 -B` または `py -3 -B` を使えます。
