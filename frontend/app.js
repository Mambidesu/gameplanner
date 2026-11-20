// AI 게임 플레이 플래너 화면 (F3018, F3019). 모든 데이터는 백엔드 API에서 받는다.
const { createApp, ref, reactive, computed, onMounted, nextTick } = Vue;
const API = window.PLANNER_API || "http://localhost:8000";

class ApiError extends Error {
  constructor(code, message) { super(message); this.code = code; }
}

async function api(path, options = {}) {
  let res;
  try {
    res = await fetch(API + path, { headers: { "Content-Type": "application/json" }, ...options });
  } catch (e) {
    throw new ApiError("NETWORK", "서버에 연결할 수 없어요. 백엔드(" + API + ")가 실행 중인지 확인해 주세요.");
  }
  if (res.status === 204) return null;
  let body = null;
  try { body = await res.json(); } catch (e) { body = null; }
  if (!res.ok) {
    const err = (body && body.error) || {};
    throw new ApiError(err.code || "HTTP_" + res.status, err.message || "요청을 처리하지 못했어요.");
  }
  return body;
}

function storageGet(key) { try { return localStorage.getItem(key); } catch (e) { return null; } }
function storageSet(key, value) {
  try { value === null ? localStorage.removeItem(key) : localStorage.setItem(key, value); } catch (e) { /* 저장소 없음 */ }
}
function today() {
  const d = new Date();
  return d.getFullYear() + "-" + String(d.getMonth() + 1).padStart(2, "0") + "-" + String(d.getDate()).padStart(2, "0");
}
function addMinutes(hhmm, minutes) {
  const [h, m] = hhmm.split(":").map(Number);
  const t = (h * 60 + m + minutes) % (24 * 60);
  return String(Math.floor(t / 60)).padStart(2, "0") + ":" + String(t % 60).padStart(2, "0");
}

createApp({
  setup() {
    const tab = ref("chat");
    const health = ref(null);
    const connectionError = ref("");

    // ---------------------------------------------------------------- 대화
    const sessionId = ref(storageGet("planner.session"));
    const messages = ref([]);
    const input = ref("");
    const busy = ref(false);
    const elapsed = ref(0);
    const selectedId = ref(null);
    const messagesEl = ref(null);
    const forms = reactive({});
    let seq = 0;
    const examples = [
      "나 포함 3명이서 오늘 저녁 8시부터 2시간 PC로 게임하려고 해. 총예산 10만 원 이내, 협동 위주로.",
      "같은 조건에서 예산만 6만 원으로.",
      "1번으로 저장해 줘",
      "4명이서 내일 밤 9시에 협동 게임 할 건데 총 2만 원 안으로.",
      "12명이서 PC 협동 MOBA 게임만, 총 1만 원.",
      "Deep Rock Galactic 몇 명까지 같이 할 수 있어?",
      "친구들이랑 싸게 게임하고 싶어.",
      "안녕! 이거 어떻게 쓰는 거야?",
    ];

    const selected = computed(() => messages.value.find(m => m.id === selectedId.value) || null);
    const healthWarnings = computed(() => {
      const h = health.value;
      if (!h) return [];
      const out = [];
      if (!h.llm.ready) out.push("LLM 키가 설정되지 않았어요. .env의 " + h.llm.missing.join(", ") + "를 확인해 주세요.");
      for (const [name, st] of Object.entries(h.tools)) {
        if (!st.ready) out.push(name + " Tool에 필요한 키가 없어요: .env의 " + st.missing.join(", "));
      }
      if (h.logging_agent === "off") out.push("로깅 Agent가 꺼져 있어 실행 로그가 저장되지 않아요.");
      return out;
    });

    function formKey(m, r) { return m.id + ":" + r.rank; }
    function saveForm(m, r) { return forms[formKey(m, r)] || {}; }
    function initForms(msg) {
      const c = msg.data.reply.criteria || {};
      for (const r of msg.data.reply.recommendations) {
        const start = c.start_time || "20:00";
        forms[formKey(msg, r)] = {
          open: false, saving: false, result: "", error: "",
          play_date: c.play_date || today(), start_time: start, end_time: c.end_time || addMinutes(start, 120),
          participant_count: c.party_size || 1, memo: "",
        };
      }
    }

    async function scrollDown() {
      await nextTick();
      if (messagesEl.value) messagesEl.value.scrollTop = messagesEl.value.scrollHeight;
    }

    async function send(text) {
      const message = (text || input.value).trim();
      if (!message || busy.value) return;
      input.value = "";
      messages.value.push({ id: ++seq, role: "user", text: message });
      busy.value = true;
      elapsed.value = 0;
      const timer = setInterval(() => { elapsed.value += 1; }, 1000);
      scrollDown();
      try {
        const data = await api("/api/chat", { method: "POST", body: JSON.stringify({ session_id: sessionId.value, message }) });
        sessionId.value = data.session_id;
        storageSet("planner.session", data.session_id);
        const msg = { id: ++seq, role: "bot", data };
        initForms(msg);
        messages.value.push(msg);
        selectedId.value = msg.id;
        connectionError.value = "";
      } catch (e) {
        const data = { status: "error", elapsed_ms: elapsed.value * 1000, replans: [], trace: [], run_id: "-",
          reply: { kind: "notice", text: e.message, recommendations: [], excluded: [], reverse_criteria: [], evidence: [], notices: [], criteria: null, fact: null, saved_plan: null, overlaps: [] } };
        messages.value.push({ id: ++seq, role: "bot", data });
        if (e.code === "NETWORK") connectionError.value = e.message;
      } finally {
        clearInterval(timer);
        busy.value = false;
        scrollDown();
      }
    }

    function newChat() {
      sessionId.value = null;
      storageSet("planner.session", null);
      messages.value = [];
      selectedId.value = null;
    }

    function toggleSave(m, r) { const f = forms[formKey(m, r)]; if (f) { f.open = !f.open; f.result = ""; f.error = ""; } }

    async function savePlan(m, r) {
      const f = forms[formKey(m, r)];
      f.saving = true; f.result = ""; f.error = "";
      try {
        const res = await api("/api/plans", { method: "POST", body: JSON.stringify({
          session_id: m.data.session_id, recommendation_rank: r.rank, play_date: f.play_date,
          start_time: f.start_time, end_time: f.end_time, participant_count: f.participant_count || null, memo: f.memo || null,
        }) });
        f.result = "계획 #" + res.plan.plan_id + "을(를) 저장했어요." +
          (res.overlaps.length ? " 같은 시간대 계획: " + res.overlaps.map(o => o.game_name + "(" + o.start_time + "~" + o.end_time + ")").join(", ") : "");
      } catch (e) {
        f.error = e.message;
      } finally {
        f.saving = false;
      }
    }

    // ---------------------------------------------------------------- 계획 관리
    const plans = ref([]);
    const planDate = ref("");
    const editing = ref(null);
    const planMsg = ref("");
    const planErr = ref("");

    async function loadPlans() {
      planErr.value = "";
      try {
        const res = await api("/api/plans" + (planDate.value ? "?date=" + planDate.value : ""));
        plans.value = res.items;
      } catch (e) { planErr.value = e.message; }
    }
    function openPlans() { tab.value = "plans"; planMsg.value = ""; loadPlans(); }
    function startEdit(p) {
      planMsg.value = "";
      editing.value = { plan_id: p.plan_id, play_date: p.play_date, start_time: p.start_time, end_time: p.end_time,
        participant_count: p.participant_count, memo: p.memo || "" };
    }
    async function saveEdit() {
      const e = editing.value;
      try {
        const res = await api("/api/plans/" + e.plan_id, { method: "PATCH", body: JSON.stringify({
          play_date: e.play_date, start_time: e.start_time, end_time: e.end_time,
          participant_count: e.participant_count, memo: e.memo }) });
        planMsg.value = "계획 #" + e.plan_id + "을(를) 수정했어요." +
          (res.overlaps.length ? " 같은 시간대 계획: " + res.overlaps.map(o => "#" + o.plan_id + " " + o.game_name).join(", ") : "");
        editing.value = null;
        await loadPlans();
      } catch (err) { planErr.value = err.message; }
    }
    async function removePlan(p) {
      if (!confirm(p.game_name + " 계획을 삭제할까요?")) return;
      try {
        await api("/api/plans/" + p.plan_id, { method: "DELETE" });
        planMsg.value = "계획 #" + p.plan_id + "을(를) 삭제했어요.";
        await loadPlans();
      } catch (e) { planErr.value = e.message; }
    }

    // ---------------------------------------------------------------- 실행 로그
    const sessions = ref([]);
    const logDetail = ref(null);
    const logErr = ref("");
    async function loadLogs() {
      logErr.value = "";
      try { sessions.value = (await api("/api/logs")).items; } catch (e) { logErr.value = e.message; }
    }
    function openLogs() { tab.value = "logs"; loadLogs(); }
    async function openLog(id) {
      try { logDetail.value = await api("/api/logs/" + encodeURIComponent(id)); } catch (e) { logErr.value = e.message; }
    }
    async function removeLog(id) {
      if (!confirm("이 세션의 실행 로그를 삭제할까요?")) return;
      try {
        await api("/api/logs/" + encodeURIComponent(id), { method: "DELETE" });
        if (logDetail.value && logDetail.value.session_id === id) logDetail.value = null;
        await loadLogs();
      } catch (e) { logErr.value = e.message; }
    }

    // ---------------------------------------------------------------- 표시 도우미
    const won = n => (n === 0 ? "무료" : (n === null || n === undefined) ? "-" : n.toLocaleString("ko-KR") + "원");
    // 서버가 KST ISO 문자열("2026-11-18T19:31:10+09:00")로 주므로 시간대 변환 없이 분까지 자른다
    const dateTime = s => s ? s.slice(0, 16).replace("T", " ") : "-";
    const usd = x =>(x === null || x === undefined) ? "-" : "$" + Number(x).toFixed(2);
    const basisLabel = b => ({ onlinecoopmax: "온라인 협동", onlinemax: "온라인 멀티" }[b] || b);
    const statusLabel = s => ({ ok: "완료", clarify: "되묻기", limit_reached: "상한 도달", error: "오류" }[s] || s || "-");
    const dealStatusLabel = s => ({ NO_DEAL: "다른 스토어 할인 정보 없음", FAILED: "할인 정보 조회 실패",
      TIMEOUT: "할인 정보 조회 실패", UPSTREAM_ERROR: "할인 정보 조회 실패", RATE_LIMITED: "할인 정보 조회 실패" }[s] || "할인 정보 없음");
    const verdictClass = v => ({ normal: "ok", anomaly: "error", indeterminate: "limit_reached" }[v] || "");
    const verdictLabel = ins => ins.verdict === "anomaly" ? "이상 징후 " + ins.warning_count + "건"
      : ins.verdict === "indeterminate" ? "판정 불가" : "이상 없음";
    const ruleStatusLabel = s => ({ ok: "정상", warning: "경고", indeterminate: "판정 불가" }[s] || s);
    function traceClass(t) {
      if (t.type === "inspection_referenced") return "t-inspect";
      if (t.type === "replan_started" || t.type === "replan_limit_reached") return "t-replan";
      if (t.type === "error" || (t.type === "tool_returned" && !t.payload.ok)) return "t-error";
      if (t.type === "llm_decision") return "t-llm";
      if (t.type === "tool_cache_hit" || t.type === "tool_skipped") return "t-cache";
      if (t.type.startsWith("tool_")) return "t-tool";
      if (t.type.startsWith("node_")) return "t-node";
      return "t-other";
    }
    function payloadSummary(e) {
      const p = e.payload || {};
      if (e.type === "tool_called") return p.tool + " " + JSON.stringify(p.args);
      if (e.type === "tool_returned") return p.tool + (p.ok ? " 성공 " + JSON.stringify(p.item_status_counts) : " 실패 " + p.error_code) + " " + p.elapsed_ms + "ms";
      if (e.type === "llm_decision") return p.kind + ": " + JSON.stringify(p.decision) + (p.reason ? " — " + p.reason : "");
      if (e.type === "node_entered" || e.type === "node_exited") return (p.elapsed_ms !== undefined ? p.elapsed_ms + "ms " : "") + JSON.stringify(p.summary || {});
      return JSON.stringify(p).slice(0, 120);
    }

    onMounted(async () => {
      try { health.value = await api("/api/health"); } catch (e) { connectionError.value = e.message; }
    });

    return { tab, health, healthWarnings, connectionError, sessionId, messages, input, busy, elapsed, selectedId,
      selected, messagesEl, examples, send, newChat, saveForm, toggleSave, savePlan,
      plans, planDate, editing, planMsg, planErr, loadPlans, openPlans, startEdit, saveEdit, removePlan,
      sessions, logDetail, logErr, loadLogs, openLogs, openLog, removeLog,
      won, usd, dateTime, basisLabel, statusLabel, dealStatusLabel, traceClass, payloadSummary, verdictClass, verdictLabel, ruleStatusLabel };
  },
}).mount("#app");
