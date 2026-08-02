const cards = document.querySelector('#cards');
const loading = document.querySelector('#loading');
const empty = document.querySelector('#empty-state');
const count = document.querySelector('#pending-count');
const modal = document.querySelector('#review-modal');
let selected = null;

function showToast(message, error = false) { const el = document.createElement('div'); el.className = `toast${error ? ' error' : ''}`; el.textContent = message; document.querySelector('#toasts').append(el); setTimeout(() => el.remove(), 4200); }
function payloadText(payload) { return typeof payload === 'string' ? payload : JSON.stringify(payload, null, 2); }
function openModal(item) { selected = item; document.querySelector('#review-detail').textContent = payloadText(item.expense_payload); modal.classList.add('open'); modal.setAttribute('aria-hidden', 'false'); }
function closeModal() { modal.classList.remove('open'); modal.setAttribute('aria-hidden', 'true'); selected = null; }
function card(item) { const el = document.createElement('article'); el.className = 'card glass'; el.innerHTML = `<header><strong>Expense review</strong><span class="badge">${item.approval_status}</span></header><pre class="payload"></pre><footer><button class="secondary">Reject</button><button class="primary">Review & approve</button></footer>`; el.querySelector('.payload').textContent = payloadText(item.expense_payload); el.querySelector('.primary').onclick = () => openModal(item); el.querySelector('.secondary').onclick = () => openModal(item); return el; }
async function refresh() { loading.hidden = false; cards.replaceChildren(); empty.hidden = true; try { const response = await fetch('/api/pending'); const data = await response.json(); if (!response.ok) throw new Error(data.detail || 'Unable to load queue'); count.textContent = data.pending.length; data.pending.forEach(item => cards.append(card(item))); empty.hidden = data.pending.length !== 0; } catch (error) { count.textContent = '—'; showToast(error.message, true); } finally { loading.hidden = true; } }
async function submitAction(approved) { if (!selected) return; const response = await fetch(`/api/action/${encodeURIComponent(selected.session_id)}`, { method: 'POST', headers: {'Content-Type':'application/json'}, body: JSON.stringify({approved, interrupt_id:selected.interrupt_id}) }); const data = await response.json(); if (!response.ok) { showToast(data.detail || 'Action failed', true); return; } showToast(approved ? 'Expense approved and agent resumed.' : 'Expense rejected and agent resumed.'); closeModal(); refresh(); }
document.querySelector('#refresh-button').onclick = refresh;
document.querySelector('#close-modal').onclick = closeModal;
document.querySelector('#modal-approve').onclick = () => submitAction(true);
document.querySelector('#modal-reject').onclick = () => submitAction(false);
refresh(); setInterval(refresh, 30000);
