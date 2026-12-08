# 入出力の決まり

2つの ONNX と、その間の後処理（`postprocess/`）の決まりです。

## 1. 検出器（`ppe_rfdetr_small_v1.onnx`、dets6）

### 入力

| 項目 | 値 |
|------|----|
| 名前 | `image` |
| 形 | `[1, 3, 512, 512]`（NCHW） |
| 色の並び | RGB |
| 値の範囲 | 0〜255 の float32（`/255` と ImageNet の平均・標準偏差での正規化はモデルの中で行う） |
| 縮小のしかた | 元の画像を **512×512 の正方形へ引き伸ばす**（縦横比を保たない。余白は入れない）。双線形補間で、縮小のときのぼかし（antialias）はかけない（`cv2.resize(..., interpolation=cv2.INTER_LINEAR)`） |

画像は EXIF の向きを直してから使います（`PIL.ImageOps.exif_transpose`）。

### 出力

| 項目 | 値 |
|------|----|
| 名前 | `dets6` |
| 形 | `[1, 300, 6]` |
| 1行の中身 | `[x1, y1, x2, y2, score, class_id]` |
| 座標 | 入力画像に対する 0〜1 の割合（左上 x1,y1・右下 x2,y2）。元の画像の幅・高さを掛ければ元に戻る |
| score | 3つの種類のスコア（sigmoid 済み、0〜1）のうち一番大きい値 |
| class_id | その種類の番号（下の表）。float32 で入っているので整数に直して使う |

| class_id | 名前 | 種類 |
|---:|---|---|
| 0 | `person` | 人 |
| 1 | `head` | 頭 |
| 2 | `vest` | 安全ベスト |

- 1行は、モデルの 300 個の問い合わせ（クエリ）の1つに当たります。行ごとに一番スコアの大きい種類を1つだけ出します。
- NMS（重なりの除去）は要りません（DETR 系のため）。頭の箱だけは、後処理で重なりをまとめます（下の 3）。
- 画像の外にはみ出しただけの予測は、モデルの中で `score = 0` にしてあります。
- すべての行で `x1 < x2` かつ `y1 < y2` になるようにしてあります。

## 2. 頭の判定器（`ppe_head_cls_v1.onnx`、p_helmet）

### 入力

| 項目 | 値 |
|------|----|
| 名前 | `image` |
| 形 | `[N, 3, 224, 224]`（NCHW、N は何個でもよい） |
| 色の並び | RGB |
| 値の範囲 | 0〜255 の float32（正規化はモデルの中で行う） |
| 切り出し | 頭の箱 `[x, y, w, h]` の中心から、一辺 `max(w, h) × (1 + 2 × 0.15)` の正方形。座標は `int()` で切り捨て、画像の外は黒で埋める。PIL の `resize((224, 224))`（bicubic）で縮める（`postprocess/heads.py` の `crop_head`） |

### 出力

| 項目 | 値 |
|------|----|
| 名前 | `p_helmet` |
| 形 | `[N]` |
| 中身 | その頭が工事用ヘルメットをかぶっている確からしさ（0〜1）。**0.5 以上で着用** |

モデルの中身: DINOv2-small の最後の層の [CLS] と、パッチの平均をつないだ 768 次元を L2 正規化し、RBF の SVM（サポートベクトル 2,040 個）の値を Platt の sigmoid で 0〜1 にしています。

## 3. 後処理と作業員ごとの結果

| しきい値 | 値 | 使うところ |
|---|---:|---|
| 検出の下限 | 0.05 | これより低い dets6 の行は捨てる |
| 人 | 0.4 | 作業員として扱う人。頭の補いをする人 |
| 頭・ベスト | 0.3 | 作業員に割り当てる部位。頭の判定器にかける頭 |
| p_helmet | 0.5 | これ以上でヘルメット着用 |
| 人の高さ | 64 画素 | ベストを「未着用」と決める人、頭の補いをする人 |

順番と決め方は README.md の「作業員ごとの決め方」と、`postprocess/heads.py`・`postprocess/workers.py` のとおりです。
作業員ごとの結果は `{"box": [x, y, w, h], "score", "helmet": "on|off|unknown", "vest": "on|off|unknown"}` です。

しきい値はすべて、学習側の検証（val）で決めました。評価用の組では調整していません。

## English summary

- Detector `ppe_rfdetr_small_v1.onnx`: input `image` float32 `[1,3,512,512]`, RGB, raw 0–255, stretched to a square with `cv2.INTER_LINEAR` (no antialias, no letterbox), EXIF orientation applied first. Output `dets6` `[1,300,6]` rows of `[x1,y1,x2,y2,score,class_id]`, normalized coordinates, one best class per query (0 person, 1 head, 2 vest), no NMS needed.
- Head classifier `ppe_head_cls_v1.onnx`: input `image` float32 `[N,3,224,224]`, RGB, raw 0–255, a square crop around a head box (side `max(w,h)*1.3`, integer-truncated, black outside the image, PIL bicubic resize). Output `p_helmet` `[N]`; helmet `on` if ≥ 0.5. Inside: DINOv2-small (CLS + mean patch tokens, L2-normalized) → RBF SVM → Platt sigmoid.
- Post-processing (`postprocess/`): detection floor 0.05, merge heads with IoU > 0.5, fallback head for persons without a head, person threshold 0.4, head/vest threshold 0.3, minimum person height 64 px for vest `off`.
