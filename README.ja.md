# Dugout Atlas v2.2

[English](README.md) · [한국어](README.ko.md) · 日本語

Dugout Atlas は、MLB の試合記録から選手のシーズン成績をたどり、投球やスイングのデータを調べられる Windows 用デスクトップアプリです。

**[Windows x64 版をダウンロード](https://github.com/dhtjr1236-eng/dugout-atlas/releases/latest)** · [インストールとバックアップ](docs/GUIDE.ja.md) · [v2.2 の変更点](docs/PATCH_v2.2.md)

ソースは **v2.2** です。画面例は以前の版を含みます。リンク先には最新の公開版が表示されます。インストール前にバージョンをご確認ください。

![アーロン・ジャッジの2025年の打撃成績、バットスピード、打球速度の分布](docs/images/player.png)

## 1試合の結果をシーズン全体と照らし合わせる

2025年9月6日のブルージェイズ戦で、アーロン・ジャッジは4打数1安打でした。シーズンを通して、どのくらいの頻度で強い打球を放っていたのでしょうか。

日付を選び、試合をダブルクリックします。打撃成績から選手を開くか、`Ctrl+K` で日本語、英語、韓国語の選手名を検索します。年度を確認して打球速度の分布を見てみましょう。バットトラッキングの詳細では、芯で捉えた割合をスイング数とコンタクト数のそれぞれを分母にして比較できます。

[データソースの表示例](docs/images/sources.png)では、空振り率の計算に使ったスイングは1,149回、バットトラッキングの集計対象は1,058回です。対象の違いに注意してください。Baseball-Reference の値が取得できない場合、bWAR は欠測のままです。FanGraphs の fWAR とは別々に扱います。

投手については、球種ごとの球速や回転数の分布を指定日の前後で比較できます。指定日は後半に含まれます。選手比較ではデータソースを絞り込めます。詳細比較では CSV 出力や同一シーズンの成績推移の再生もできます。

## 開発者向け

Python 3.13 x64 を用意し、`install.bat` で仮想環境の作成とテストを行ってから `run.bat` で起動します。インストーラー版には実行環境が含まれています。

[設計とデータ処理](ARCHITECTURE.md) · [指標の計算方法](docs/ANALYSIS.md) · [ビルドと検証](docs/DEVELOPMENT.md)

MLB やデータ提供元とは独立したプロジェクトです。取得できるデータは提供元の利用条件や応答状況によって異なります。

## License / Attribution

[GPL-3.0-only](LICENSE) · [Author attribution and redistribution notice](NOTICE) · [Third-party rights](docs/RIGHTS.md).
