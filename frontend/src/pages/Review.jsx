import React, { useEffect, useState } from "react";
import { AnimatePresence, motion } from "framer-motion";
import {
  ArrowUpRight, BadgeCheck, BrainCircuit, ChevronDown, CircleHelp, ClipboardCheck, CreditCard, FileClock, FileWarning, Gauge, History, Inbox,
  Loader2, MessageSquarePlus, RefreshCw, RotateCcw, Search, ShieldX, ThumbsDown, ThumbsUp, TriangleAlert,
} from "lucide-react";
import { api } from "@/api";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card } from "@/components/ui/card";
import { Input, Textarea } from "@/components/ui/input";
import { Tabs, TabsList, TabsTrigger } from "@/components/ui/tabs";
import { Alert, DataList, Empty, Skeleton } from "@/components/ui/misc";
import { Sheet, SheetContent, SheetDescription, SheetHeader, SheetTitle } from "@/components/ui/sheet";
import { useToast } from "@/components/ui/toast";
import {
  CaseStatusBadge, FactorList, PageHeader, RiskGauge, RiskScoreBar, SeverityBadge, SeverityRail,
} from "@/components/fraud";
import { navigate, usePoll } from "@/lib/hooks";
import { FEATURE_LABELS, can, cn, fmtDate, fmtTs, money, num, severityOf } from "@/lib/utils";

const VIEWS = {
  open: { label: "Đang mở", params: { status: "open" } },
  HIGH: { label: "HIGH", params: { status: "open", route: "HIGH" } },
  MEDIUM: { label: "MEDIUM", params: { status: "open", route: "MEDIUM" } },
  UNSCORED: { label: "UNSCORED", params: { status: "open", route: "UNSCORED" } },
  escalated: { label: "Chuyển cấp", params: { status: "open", assigned_role: "risk_lead" } },
  closed: { label: "Đã đóng", params: { status: "closed" } },
};
const ACTION_LABELS = {
  NOTE: "Ghi nhận định", INVESTIGATE: "Điều tra thêm", ESCALATE: "Chuyển cấp", CLOSE_FRAUD: "Đóng: gian lận",
  CLOSE_LEGIT: "Đóng: hợp lệ", CLOSE_INVALID: "Đóng: lỗi dữ liệu", CLOSE_INCONCLUSIVE: "Đóng: không đủ bằng chứng", CLOSE_RESCORED: "Đóng: chấm lại ra LOW", REGENERATE_BRIEF: "Soạn lại brief", BRIEF_USEFUL: "Brief hữu ích", BRIEF_NOT_USEFUL: "Brief không hữu ích",
};

// ------------------------------------------------------------------ hàng đợi
function QueueList({ items, selected, onSelect }) {
  if (!items) return <div className="space-y-2 p-3">{Array.from({ length: 6 }).map((_, i) => <Skeleton key={i} className="h-16" />)}</div>;
  if (!items.length) return <Empty icon={Inbox} title="Hàng đợi trống">Không có hồ sơ phù hợp.</Empty>;
  return (
    <div className="space-y-1.5 p-2">
      {items.map((c) => {
        const sev = severityOf(c.route, c.score);
        return (
          <button key={c.id} onClick={() => onSelect(c.id)}
            className={cn("relative w-full overflow-hidden rounded-lg border bg-card py-2.5 pl-4 pr-3 text-left transition-colors hover:bg-muted/50",
              selected === c.id && "border-primary/50 bg-primary/5 ring-1 ring-primary/30")}>
            <SeverityRail level={sev} />
            <div className="flex items-center justify-between gap-2">
              <span className="text-sm font-semibold">#{c.id} <span className="font-normal tabular">{money(c.amt)}</span></span>
              <SeverityBadge level={sev} />
            </div>
            <div className="mt-1 flex items-center justify-between gap-2 text-xs text-muted-foreground">
              <span className="truncate">{c.category || "—"} · {c.card_last4 ? `•••• ${c.card_last4}` : "—"}</span>
              <span className="tabular">{c.score != null ? Number(c.score).toFixed(3) : "—"}</span>
            </div>
            <div className="mt-1.5 flex items-center justify-between gap-2">
              <CaseStatusBadge status={c.status} />
              <span className="text-[11px] text-muted-foreground">{c.brief_source === "llm" ? "Brief LLM" : c.brief_source === "fallback" ? "Brief mẫu" : "Đang soạn brief"}</span>
            </div>
          </button>
        );
      })}
    </div>
  );
}

// ------------------------------------------------------------------ chi tiết hồ sơ
function Section({ icon: Icon, title, badge, defaultOpen = true, children }) {
  const [open, setOpen] = useState(defaultOpen);
  return (
    <Card className="overflow-hidden">
      <button onClick={() => setOpen(!open)} className="flex w-full items-center gap-2 px-4 py-3 text-left hover:bg-muted/40">
        <Icon className="size-4 text-primary" /><span className="flex-1 text-sm font-semibold">{title}</span>{badge}
        <ChevronDown className={cn("size-4 text-muted-foreground transition-transform", open && "rotate-180")} />
      </button>
      <AnimatePresence initial={false}>
        {open && (
          <motion.div initial={{ height: 0, opacity: 0 }} animate={{ height: "auto", opacity: 1 }} exit={{ height: 0, opacity: 0 }} transition={{ duration: 0.2 }}>
            <div className="border-t px-4 py-4">{children}</div>
          </motion.div>
        )}
      </AnimatePresence>
    </Card>
  );
}

/** Lý do LLM không phản hồi, viết cho chuyên viên đọc (mã lỗi gốc vẫn hiện ở dòng dưới). */
function llmProblem(msg) {
  const code = Number((msg.match(/'(\d{3}) /) || [])[1]);
  if (/chưa cấu hình LLM_API_KEY/.test(msg)) return "Chưa cấu hình LLM_API_KEY.";
  if (code === 503 || code === 502 || code === 500 || code === 504) return `Máy chủ LLM đang quá tải hoặc tạm ngừng (lỗi ${code} phía nhà cung cấp).`;
  if (code === 429) return "Đã hết hạn mức gọi LLM trong lúc này (lỗi 429).";
  if (code === 401 || code === 403) return `LLM từ chối API key (lỗi ${code}): kiểm tra LLM_API_KEY.`;
  if (code === 404) return "Không tìm thấy model (lỗi 404): kiểm tra LLM_MODEL.";
  if (/Timeout/i.test(msg)) return "LLM trả lời quá thời gian chờ.";
  if (/Connect/i.test(msg)) return "Không kết nối được tới LLM: kiểm tra LLM_BASE_URL và mạng.";
  return "LLM không phản hồi.";
}

/** Brief mẫu được dùng vì: LLM không phản hồi, và/hoặc brief LLM viết ra không qua bộ kiểm tra (guardrail). */
function BriefIssues({ rejections }) {
  const flat = rejections.flatMap((r) => (Array.isArray(r) ? r : [r])).map(String);
  const down = flat.filter((x) => x.startsWith("LLM_UNAVAILABLE"));
  const rejected = flat.filter((x) => !x.startsWith("LLM_UNAVAILABLE"));
  return (<>
    {down.length > 0 && (
      <Alert variant="warn" icon={TriangleAlert} title="LLM không phản hồi – đang dùng brief mẫu">
        <p>{llmProblem(down[down.length - 1])} Điểm và phân luồng không bị ảnh hưởng. Bấm <b>Soạn lại brief</b> để thử lại.</p>
        <p className="mt-1 break-all font-mono text-[11px] opacity-70">{down[down.length - 1].replace(/^LLM_UNAVAILABLE:\s*/, "").split("\n")[0]}</p>
      </Alert>
    )}
    {rejected.length > 0 && (
      <Alert variant="warn" icon={TriangleAlert} title="Brief LLM bị bộ kiểm tra loại">{rejected.join("; ")}</Alert>
    )}
  </>);
}

function Brief({ d, onFeedback }) {
  if (d.brief_holdout) return <p className="text-sm text-muted-foreground">Hồ sơ thuộc nhóm đối chứng: brief không hiển thị (dùng để đo giá trị của brief).</p>;
  const brief = d.brief;
  if (!brief) return <p className="flex items-center gap-2 text-sm text-muted-foreground"><Loader2 className="size-4 animate-spin" />Brief đang được soạn{d.brief_job?.last_error ? ` (lỗi gần nhất: ${d.brief_job.last_error})` : ""}…</p>;
  const b = brief.brief;
  const rej = brief.guardrail?.rejections || [];
  return (
    <div className="space-y-4 text-sm">
      <div className="flex flex-wrap items-center gap-2 text-xs text-muted-foreground">
        {brief.brief_source === "llm" ? <Badge variant="info"><BrainCircuit />LLM · {brief.llm_model}</Badge> : <Badge variant="secondary">Brief dạng mẫu</Badge>}
        <span>playbook {brief.kb_version}</span><span>· đoạn: {(brief.chunk_ids || []).join(", ") || "–"}</span>
      </div>
      {brief.brief_source === "fallback" && <BriefIssues rejections={rej} />}
      <div><p className="mb-1 text-xs font-semibold uppercase tracking-wide text-muted-foreground">Tóm tắt</p>
        <ul className="list-disc space-y-1 pl-5">{b.summary.map((s, i) => <li key={i}>{s.text}</li>)}</ul></div>
      <div><p className="mb-1 text-xs font-semibold uppercase tracking-wide text-muted-foreground">Tín hiệu rủi ro</p>
        {b.risk_signals.length ? <ul className="space-y-1">{b.risk_signals.map((s, i) => (
          <li key={i} className="flex gap-2"><TriangleAlert className="mt-0.5 size-3.5 shrink-0 text-high" />{s.signal}</li>))}</ul>
          : <p className="text-muted-foreground">Không có.</p>}</div>
      <div><p className="mb-1 text-xs font-semibold uppercase tracking-wide text-muted-foreground">Các bước kiểm tra</p>
        <ol className="space-y-1.5">{b.checklist.map((c, i) => (
          <li key={i} className="flex gap-2"><span className="grid size-5 shrink-0 place-items-center rounded-full bg-primary/10 text-[11px] font-semibold text-primary">{i + 1}</span>
            <span>{c.step} <span className="text-xs text-muted-foreground">[{c.source}]</span></span></li>))}</ol></div>
      {b.limitations?.length > 0 && <div><p className="mb-1 text-xs font-semibold uppercase tracking-wide text-muted-foreground">Giới hạn</p>
        <ul className="list-disc space-y-1 pl-5 text-muted-foreground">{b.limitations.map((l, i) => <li key={i}>{l}</li>)}</ul></div>}
      <p className="border-t pt-2 text-xs italic text-muted-foreground">{b.disclaimer}</p>
      <div className="flex flex-wrap items-center gap-2">
        <span className="text-xs text-muted-foreground">Brief có hữu ích không?</span>
        <Button size="sm" variant="outline" onClick={() => onFeedback("BRIEF_USEFUL", brief.id)}><ThumbsUp />Hữu ích</Button>
        <Button size="sm" variant="outline" onClick={() => onFeedback("BRIEF_NOT_USEFUL", brief.id)}><ThumbsDown />Không</Button>
      </div>
    </div>
  );
}

function CaseDetail({ id, user, onChanged, onNext }) {
  const [d, setD] = useState(null);
  const [note, setNote] = useState("");
  const [busy, setBusy] = useState("");
  const [err, setErr] = useState("");
  const toast = useToast();
  const canAct = can(user, "analyst", "risk_lead");

  const load = usePoll(() => api.caseDetail(id).then((x) => { setD(x); setErr(""); }).catch((e) => setErr(e.message)), 10000, [id]);
  useEffect(() => { setD(null); setNote(""); if (canAct) api.act(id, "VIEW", null).catch(() => {}); }, [id]);

  const act = async (action, goNext) => {
    if (action.startsWith("CLOSE") && !window.confirm(`${ACTION_LABELS[action]} hồ sơ #${id}?`)) return;
    setBusy(action);
    try {
      await api.act(id, action, note); setNote(""); toast(`#${id}: ${ACTION_LABELS[action]}`); onChanged();
      if (goNext) onNext(); else load();
    } catch (e) { toast(e.message, "error"); } finally { setBusy(""); }
  };
  const feedback = async (action, briefId) => {
    try { await api.act(id, action, `brief_id=${briefId}`); toast("Đã ghi nhận đánh giá brief"); load(); } catch (e) { toast(e.message, "error"); }
  };

  if (!d) return err ? <Alert variant="error" title="Không tải được hồ sơ">{err}</Alert> : <div className="space-y-3"><Skeleton className="h-40" /><Skeleton className="h-64" /></div>;
  const c = d.case;
  const f = c.features || {};
  const sev = severityOf(c.route, c.score);
  const closed = c.status.startsWith("CLOSED");
  // hồ sơ đã chuyển cấp thuộc về Risk Lead cho tới khi đóng (API cũng chặn): chuyên viên chỉ còn ghi nhận định
  const leadOnly = c.assigned_role === "risk_lead" && user.role !== "risk_lead";
  const history = d.actions.filter((a) => a.action !== "VIEW");

  return (
    <div className="space-y-4">
      <Card className="relative overflow-hidden p-5">
        <SeverityRail level={sev} />
        <div className="flex flex-wrap items-start justify-between gap-4">
          <div className="space-y-2">
            <div className="flex flex-wrap items-center gap-2">
              <h2 className="text-xl font-bold">Hồ sơ #{c.id}</h2><SeverityBadge level={sev} /><CaseStatusBadge status={c.status} />
              {c.assigned_role === "risk_lead" && <Badge variant="HIGH">Risk Lead phụ trách</Badge>}
            </div>
            <p className="text-3xl font-bold tabular">{money(c.amt)}</p>
            <p className="text-sm text-muted-foreground">{c.merchant?.replace(/^fraud_/, "") || "—"} · {c.category} · {c.card_last4 ? `thẻ •••• ${c.card_last4}` : "thẻ ?"} · {fmtTs(c.event_ts)}</p>
            <p className="font-mono text-xs text-muted-foreground">{c.trans_num} · tạo {fmtDate(c.created_at)}</p>
          </div>
          <RiskGauge score={c.score} tMed={c.t_medium} tHigh={c.t_high} />
        </div>
      </Card>

      <div className="grid gap-4 xl:grid-cols-5">
        <div className="space-y-4 xl:col-span-3">
          <Section icon={BrainCircuit} title="Case Brief" badge={d.brief && <Badge variant={d.brief.brief_source === "llm" ? "info" : "secondary"}>{d.brief.brief_source}</Badge>}>
            <Brief d={d} onFeedback={feedback} />
          </Section>
          <Section icon={Gauge} title="Điểm và giải thích">
            <div className="space-y-4">
              <RiskScoreBar score={c.score} tMed={c.t_medium} tHigh={c.t_high} />
              <DataList items={[
                ["Trạng thái chấm", `${c.score_status}${c.score_error ? ` (${c.score_error})` : ""}`],
                ["Ngưỡng", `MEDIUM ≥ ${num(c.t_medium, 5)} · HIGH ≥ ${num(c.t_high, 5)}`],
                ["Model / config", <span key="m" className="font-mono text-xs">{c.model_version || "–"} · {c.config_version || "–"}</span>],
                ["Phiên bản dữ liệu", <span key="dv" className="font-mono text-xs">{c.data_version || "–"}</span>],
                c.validation_errors?.length ? ["Lỗi dữ liệu", <span key="v" className="flex flex-wrap gap-1">{c.validation_errors.map((e) => <Badge key={e} variant="UNSCORED">{e}</Badge>)}</span>] : null,
              ]} />
              <FactorList factors={d.factors ?? d.brief?.factors} />
            </div>
          </Section>
          <Section icon={CreditCard} title="Hành vi thẻ (feature)" defaultOpen={false}>
            <div className="grid grid-cols-2 gap-2 sm:grid-cols-3">
              {Object.keys(FEATURE_LABELS).filter((k) => f[k] != null).map((k) => (
                <div key={k} className="rounded-md border px-2.5 py-1.5 text-xs">
                  <p className="text-muted-foreground">{FEATURE_LABELS[k]}</p><p className="font-semibold tabular">{typeof f[k] === "number" ? num(f[k], 2) : String(f[k])}</p>
                </div>
              ))}
            </div>
          </Section>
        </div>

        <div className="space-y-4 xl:col-span-2">
          <Card className="p-4 xl:sticky xl:top-20">
            <p className="mb-3 flex items-center gap-2 text-sm font-semibold"><ClipboardCheck className="size-4 text-primary" />Quyết định</p>
            {!canAct ? <p className="text-sm text-muted-foreground">Vai trò {user.role} chỉ xem, không xử lý hồ sơ.</p>
              : closed ? <Alert icon={BadgeCheck} title="Hồ sơ đã đóng">Xem lịch sử thao tác bên dưới.</Alert> : (
              <div className="space-y-3">
                <Textarea value={note} onChange={(e) => setNote(e.target.value)} placeholder="Nhận định của chuyên viên (bắt buộc khi đóng hồ sơ)…" rows={4} />
                <div className="grid grid-cols-2 gap-2">
                  <Button variant="destructive" disabled={!note.trim() || leadOnly || !!busy} onClick={() => act("CLOSE_FRAUD", true)}>
                    {busy === "CLOSE_FRAUD" ? <Loader2 className="animate-spin" /> : <ShieldX />}Gian lận
                  </Button>
                  <Button variant="success" disabled={!note.trim() || leadOnly || !!busy} onClick={() => act("CLOSE_LEGIT", true)}>
                    {busy === "CLOSE_LEGIT" ? <Loader2 className="animate-spin" /> : <BadgeCheck />}Hợp lệ
                  </Button>
                </div>
                {c.txn_status === "INVALID" ? (
                  <Button variant="secondary" className="w-full" disabled={!note.trim() || leadOnly || !!busy} onClick={() => act("CLOSE_INVALID", true)}>
                    {busy === "CLOSE_INVALID" ? <Loader2 className="animate-spin" /> : <FileWarning />}Lỗi dữ liệu – không kết luận được
                  </Button>
                ) : (
                  <Button variant="secondary" className="w-full" disabled={!note.trim() || leadOnly || !!busy} onClick={() => act("CLOSE_INCONCLUSIVE", true)}
                    title="Đã điều tra nhưng không đủ bằng chứng để kết luận gian lận hay hợp lệ (PB-15)">
                    {busy === "CLOSE_INCONCLUSIVE" ? <Loader2 className="animate-spin" /> : <CircleHelp />}Không đủ bằng chứng để kết luận
                  </Button>
                )}
                <div className="grid grid-cols-2 gap-2">
                  <Button variant="outline" size="sm" disabled={!!busy || leadOnly || c.status === "INVESTIGATING"} onClick={() => act("INVESTIGATE")}><Search />Điều tra thêm</Button>
                  <Button variant="outline" size="sm" disabled={!!busy || c.assigned_role === "risk_lead"} onClick={() => act("ESCALATE")}><ArrowUpRight />Chuyển cấp</Button>
                  <Button variant="outline" size="sm" disabled={!note.trim() || !!busy} onClick={() => act("NOTE")}><MessageSquarePlus />Ghi nhận định</Button>
                  <Button variant="outline" size="sm" disabled={!!busy} onClick={() => act("REGENERATE_BRIEF")}><RefreshCw />Soạn lại brief</Button>
                </div>
                {leadOnly && <p className="text-xs text-muted-foreground">Hồ sơ đã chuyển cấp: chỉ Risk Lead được đổi trạng thái hoặc đóng.</p>}
                <p className="text-[11px] text-muted-foreground">Đóng hồ sơ sẽ tự chuyển sang hồ sơ tiếp theo trong hàng đợi.</p>
              </div>
            )}
          </Card>
          <Section icon={History} title="Lịch sử thao tác" badge={<Badge variant="secondary">{history.length}</Badge>}>
            {!history.length ? <p className="text-sm text-muted-foreground">Chưa có thao tác.</p> : (
              <ol className="relative space-y-3 border-l pl-4">
                {history.map((a, i) => (
                  <li key={i} className="relative text-sm">
                    <span className="absolute -left-[21px] top-1.5 size-2.5 rounded-full border-2 border-background bg-primary" />
                    <p><b>{a.actor}</b> <span className="text-muted-foreground">({a.role})</span> · {ACTION_LABELS[a.action] || a.action}</p>
                    {a.note && <p className="text-muted-foreground">“{a.note}”</p>}
                    <p className="text-xs text-muted-foreground">{fmtDate(a.created_at)}</p>
                  </li>
                ))}
              </ol>
            )}
          </Section>
          <Button variant="ghost" size="sm" asChild className="w-full"><a href={`#/transactions?q=${encodeURIComponent(c.trans_num || "")}`}><FileClock />Xem giao dịch trong danh sách</a></Button>
        </div>
      </div>
    </div>
  );
}

// Risk Lead: chấm bù các giao dịch hợp lệ bị UNSCORED lúc Scorer/Redis lỗi (job nền, cùng hàm với lệnh admin rescore-unscored)
function RescoreUnscored({ onDone }) {
  const [open, setOpen] = useState(false);
  const [count, setCount] = useState(null);
  const [job, setJob] = useState(null);
  const toast = useToast();
  const running = job && ["RUNNING", "STOPPING"].includes(job.status);
  const r = job?.result?.routes || {};

  const show = (v) => {
    setOpen(v);
    if (v && !running) { setJob(null); setCount(null); api.rescoreCount().then((d) => setCount(d.count)).catch((e) => { toast(e.message, "error"); setOpen(false); }); }
  };
  const run = () => api.rescoreUnscored().then(setJob).catch((e) => toast(e.message, "error"));
  useEffect(() => {
    if (!running) return undefined;
    const t = setInterval(() => api.job(job.id).then((j) => {
      setJob(j);
      if (!["RUNNING", "STOPPING"].includes(j.status)) onDone();
    }).catch(() => {}), 1000);
    return () => clearInterval(t);
  }, [running, job?.id]);

  return (
    <Sheet open={open} onOpenChange={show}>
      <Button variant="outline" size="sm" onClick={() => show(true)}><RotateCcw />Chấm lại hồ sơ bị lỡ</Button>
      <SheetContent side="center">
        <SheetHeader>
          <SheetTitle>Chấm lại hồ sơ bị lỡ</SheetTitle>
          <SheetDescription>Chấm điểm các giao dịch hợp lệ chưa có điểm vì dịch vụ bị lỗi. Điểm thấp thì hồ sơ được đóng, đứng tên bạn. Điểm MEDIUM hoặc HIGH thì hồ sơ vẫn mở để chuyên viên xử lý.</SheetDescription>
        </SheetHeader>
        {running ? <Alert icon={Loader2} title={`Đang chấm lại ${num(job.progress?.done || 0)}/${num(job.progress?.total ?? count)} giao dịch…`} />
          : job?.status === "FAILED" ? <Alert variant="error" title="Chưa chấm lại được">{job.error}</Alert>
          : job ? <Alert icon={BadgeCheck} title={`Đã chấm lại ${num(job.progress?.done || 0)} giao dịch`}>LOW (đã đóng): {num(r.LOW || 0)} · MEDIUM: {num(r.MEDIUM || 0)} · HIGH: {num(r.HIGH || 0)}</Alert>
          : count == null ? <Skeleton className="h-16" />
          : count === 0 ? <Alert title="Không có giao dịch nào cần chấm lại" />
          : (
            <div className="flex items-center justify-between gap-2 rounded-lg border p-3 text-sm">
              <p><b className="tabular">{num(count)}</b> giao dịch đang chờ chấm lại</p>
              <Button onClick={run}><RotateCcw />Chấm lại</Button>
            </div>
          )}
      </SheetContent>
    </Sheet>
  );
}

// Risk Lead: đóng một lần mọi hồ sơ đang mở của payload lỗi (vd. lỗi do simulator tiêm vào) thành CLOSED_INVALID
function BulkCloseInvalid({ onDone }) {
  const [open, setOpen] = useState(false);
  const [preview, setPreview] = useState(null);
  const [note, setNote] = useState("Payload lỗi (dữ liệu kiểm thử) – không có dữ liệu để kết luận");
  const [busy, setBusy] = useState(false);
  const toast = useToast();

  const show = (v) => {
    setOpen(v);
    if (v) { setPreview(null); api.bulkCloseInvalid("", true).then(setPreview).catch((e) => { toast(e.message, "error"); setOpen(false); }); }
  };
  const run = async () => {
    setBusy(true);
    try {
      const r = await api.bulkCloseInvalid(note, false);
      toast(`Đã đóng ${num(r.closed)} hồ sơ dữ liệu lỗi${r.more ? " – còn nữa, chạy lại để đóng tiếp" : ""}`);
      setOpen(false);
      onDone();
    } catch (e) { toast(e.message, "error"); } finally { setBusy(false); }
  };

  return (
    <Sheet open={open} onOpenChange={show}>
      <Button variant="outline" size="sm" onClick={() => show(true)}><FileWarning />Đóng hàng loạt dữ liệu lỗi</Button>
      <SheetContent side="center">
        <SheetHeader>
          <SheetTitle>Đóng hàng loạt hồ sơ dữ liệu lỗi</SheetTitle>
          <SheetDescription>Đóng mọi hồ sơ đang mở của giao dịch có payload lỗi (INVALID) thành "Đóng: dữ liệu lỗi". Hồ sơ UNSCORED do scorer lỗi không bị ảnh hưởng. Mỗi hồ sơ được ghi thao tác và audit riêng.</SheetDescription>
        </SheetHeader>
        {!preview ? <Skeleton className="h-24" /> : preview.count === 0 ? <Alert title="Không còn hồ sơ dữ liệu lỗi nào đang mở" /> : (
          <>
            <div className="rounded-lg border p-3 text-sm">
              <p className="mb-2 font-medium"><span className="tabular">{num(preview.count)}</span> hồ sơ sẽ được đóng</p>
              <div className="flex flex-wrap gap-1.5">{preview.by_error.slice(0, 12).map((r) => <Badge key={r.error} variant="UNSCORED">{r.error}: {num(r.n)}</Badge>)}</div>
            </div>
            <Textarea value={note} onChange={(e) => setNote(e.target.value)} rows={3} placeholder="Nhận định (bắt buộc)" />
            <div className="flex justify-end gap-2">
              <Button variant="ghost" onClick={() => setOpen(false)}>Hủy</Button>
              <Button variant="destructive" disabled={busy || !note.trim()} onClick={run}>{busy && <Loader2 className="animate-spin" />}Đóng {num(preview.count)} hồ sơ</Button>
            </div>
          </>
        )}
      </SheetContent>
    </Sheet>
  );
}

export default function Review({ user, caseId }) {
  const [view, setView] = useState("open");
  const [items, setItems] = useState(null);
  const [q, setQ] = useState("");
  const [counts, setCounts] = useState({});

  const reload = usePoll(() => {
    api.cases({ ...VIEWS[view].params, limit: 200 }).then((d) => setItems(d.items)).catch(() => setItems([]));
    api.stats().then((s) => setCounts(Object.fromEntries(s.open_cases.map((r) => [r.route, r.n])))).catch(() => {});
  }, 15000, [view]);

  const needle = q.trim().toLowerCase();
  const shown = (items || []).filter((c) => !needle || [c.id, c.trans_num, c.card_last4, c.category, c.merchant].some((v) => String(v ?? "").toLowerCase().includes(needle)));
  const select = (id) => navigate(`/review/${id}`);
  const next = () => {
    const i = shown.findIndex((c) => c.id === caseId);
    const n = shown[i + 1] || shown.find((c) => c.id !== caseId);
    if (n) select(n.id); else navigate("/review");
  };
  // chọn hồ sơ đầu tiên khi chưa chọn
  useEffect(() => { if (!caseId && shown.length && window.innerWidth >= 1024) select(shown[0].id); }, [caseId, items]);

  return (
    <>
      <PageHeader title="Xử lý thủ công" description="Review hồ sơ theo thứ tự HIGH → MEDIUM → UNSCORED, trong mỗi mức theo điểm rồi số tiền.">
        {can(user, "risk_lead") && <RescoreUnscored onDone={reload} />}
        {can(user, "risk_lead") && <BulkCloseInvalid onDone={reload} />}
        <Button variant="outline" size="sm" onClick={reload}><RefreshCw />Làm mới</Button>
      </PageHeader>
      <div className="grid gap-4 lg:grid-cols-[360px_1fr]">
        <Card className="flex max-h-[calc(100vh-170px)] flex-col overflow-hidden lg:sticky lg:top-20">
          <div className="space-y-2 border-b p-3">
            <Tabs value={view} onValueChange={setView}>
              <TabsList className="h-auto w-full flex-wrap justify-start">
                {Object.entries(VIEWS).map(([k, v]) => (
                  <TabsTrigger key={k} value={k} className="text-xs">{v.label}{counts[k] ? <span className="ml-1 rounded bg-muted px-1 tabular">{counts[k]}</span> : null}</TabsTrigger>
                ))}
              </TabsList>
            </Tabs>
            <div className="relative">
              <Search className="absolute left-2.5 top-2.5 size-4 text-muted-foreground" />
              <Input value={q} onChange={(e) => setQ(e.target.value)} placeholder="Lọc: mã hồ sơ, thẻ, merchant…" className="pl-8" />
            </div>
            <p className="text-xs text-muted-foreground">{num(shown.length)} hồ sơ{items?.length === 200 ? " (200 đầu tiên)" : ""}</p>
          </div>
          <div className="flex-1 overflow-y-auto"><QueueList items={items && shown} selected={caseId} onSelect={select} /></div>
        </Card>
        <div className="min-w-0">
          {caseId ? <CaseDetail key={caseId} id={caseId} user={user} onChanged={reload} onNext={next} />
            : <Card><Empty icon={ClipboardCheck} title="Chọn một hồ sơ để bắt đầu review">Hồ sơ được tạo tự động cho giao dịch MEDIUM, HIGH và UNSCORED.</Empty></Card>}
        </div>
      </div>
    </>
  );
}
