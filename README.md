# AppealableEscrow — LLM-court escrow with a bonded appeal round

Intelligent Contracts (Builder) bài thứ hai, kế thừa pattern ComputeEscrow
(`hidden_files/mission101-build/contract/ComputeEscrow.py`, đã deploy Studio
61999 và nộp 09/12). Điểm mới: vòng **appeal có bond**.

## Logic

- `create_deal(seller, task)` payable — buyer escrow `msg.value`.
- `deliver` (seller) → `confirm_delivery` (buyer) trả seller ngay, `FINAL`.
- `dispute` (buyer) → `judge` (ai cũng gọi được): LLM court
  (`gl.eq_principle.prompt_comparative` + `gl.nondet.exec_prompt`, JSON
  verdict) quyết RELEASE/REFUND, **chưa trả tiền** — verdict text lưu
  on-chain, trạng thái `JUDGED`, mở cửa sổ appeal (constructor arg, giây).
- `appeal(deal_id, grounds)` payable — chỉ bên thua, trong cửa sổ, bond
  **≥ 50% giá escrow** → `APPEALED`.
- `judge_appeal` — tòa vòng hai thấy verdict + reasoning vòng một + grounds,
  chỉ OVERTURN khi verdict đầu rõ ràng sai:
  - OVERTURN: escrow trả ngược bên kia, bond hoàn appellant.
  - UPHOLD: winner vòng một nhận escrow + bond bị tịch thu.
- `finalize` — không ai appeal: trả winner sau khi hết cửa sổ, hoặc ngay
  nếu bên thua gọi (waive appeal).
- Verdict không parse được: vòng một mặc định REFUND, appeal mặc định
  UPHOLD — tiền không di chuyển theo câu trả lời malformed.
- Cả hai prompt tag task/delivery/dispute/grounds là untrusted data.
- Clock: `gl.message_raw["datetime"]` ISO-8601 (fallback
  `gl.message.datetime`, rồi `datetime.now` — GenVM pin theo tx).

## File

- `contract/AppealableEscrow.py` — contract (Depends header giống ComputeEscrow).
- `demo/drive.py` — driver 3 deal mẫu, ghi `demo/proof.json`.
- `tests/test_local.py` — test state machine local bằng stub genlayer
  (không mạng): happy, refund+finalize, overturn, uphold, unparseable,
  guard rails. Chạy: `python3 tests/test_local.py` → ALL LOCAL TESTS PASSED
  (đã chạy 13/12).

## Deploy + chạy 3 deal (bước sau, qua Chrome chủ nhân / Studio)

Cách A — driver tự deploy + chạy hết (khuyến nghị, giống lần ComputeEscrow):
từ thư mục này, dùng venv sẵn có của Compute & Prove:

```
../../hidden_files/mission101-build/.venv/bin/python demo/drive.py --appeal-window 300
```

Driver tạo ví buyer/seller throwaway trong RAM, fund test GEN qua
`sim_fundAccount`, deploy contract, chạy deal 1 RELEASE / deal 2
REFUND+finalize / deal 3 appeal bond 0.5 GEN, ghi `demo/proof.json`.
Lưu ý: `judge`/`judge_appeal` là tx LLM consensus, finalize có thể mất vài
phút; appeal phải gửi trong cửa sổ 300s sau verdict vòng một — đừng dừng
giữa chừng. Muốn chứng minh hết cửa sổ thật thay vì waiver:
thêm `--wait-window` (driver ngủ tới deadline deal 2 rồi mới finalize).

Cách B — deploy tay trên Studio UI (Chrome chủ nhân): mở
studio.genlayer.com, tạo contract mới, paste toàn bộ
`contract/AppealableEscrow.py`, deploy với constructor arg
`appeal_window_seconds = 300`, ghi lại địa chỉ, rồi chạy driver với
`--contract 0x...` để chạy 3 deal + proof.

Sau khi chạy: lấy địa chỉ contract, số tx, verdict nguyên văn từ
`demo/proof.json` thay vào Description trong
`../builder-intelligent-contracts-appealable-escrow.md` (deal 3 thực tế
UPHOLD hay OVERTURN thì viết đúng như vậy), rồi mới nộp Portal.
