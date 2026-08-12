#!/bin/bash
# 01_extract_note_list.sh - 从小红书笔记管理页加载全部笔记并提取列表
# 用法: bash 01_extract_note_list.sh TASK_SPACE OUTPUT [START_DATE] [END_DATE]

set -eu

usage() {
  echo "用法: $0 TASK_SPACE OUTPUT [START_DATE] [END_DATE]" >&2
  exit 2
}

[ "$#" -ge 2 ] && [ "$#" -le 4 ] || usage

TASK_SPACE=$1
OUTPUT=$2
START_DATE=${3:-}
END_DATE=${4:-}

[ -n "$TASK_SPACE" ] && [ -n "$OUTPUT" ] || usage

if [ -n "$START_DATE" ] && ! printf '%s\n' "$START_DATE" | grep -Eq '^[0-9]{4}-[0-9]{2}-[0-9]{2}$'; then
  echo "START_DATE 必须为 YYYY-MM-DD" >&2
  exit 2
fi
if [ -n "$END_DATE" ] && ! printf '%s\n' "$END_DATE" | grep -Eq '^[0-9]{4}-[0-9]{2}-[0-9]{2}$'; then
  echo "END_DATE 必须为 YYYY-MM-DD" >&2
  exit 2
fi
if [ -e "$OUTPUT" ] && [ "${XHS_FORCE:-0}" != "1" ]; then
  echo "输出文件已存在；如需覆盖，请设置 XHS_FORCE=1: $OUTPUT" >&2
  exit 1
fi

if [ -n "${EGO_BROWSER:-}" ]; then
  EGO_BROWSER_BIN=$EGO_BROWSER
else
  EGO_BROWSER_BIN=$(command -v ego-browser || true)
fi
if [ -z "$EGO_BROWSER_BIN" ] || [ ! -x "$EGO_BROWSER_BIN" ]; then
  echo "找不到可执行的 ego-browser；请设置 EGO_BROWSER 或加入 PATH" >&2
  exit 127
fi

XHS_TASK_SPACE=$TASK_SPACE \
XHS_OUTPUT=$OUTPUT \
XHS_START_DATE=$START_DATE \
XHS_END_DATE=$END_DATE \
XHS_FORCE=${XHS_FORCE:-0} \
"$EGO_BROWSER_BIN" nodejs <<'SCRIPT_EOF'
const taskSpace = process.env.XHS_TASK_SPACE
const output = process.env.XHS_OUTPUT
const startDate = process.env.XHS_START_DATE
const endDate = process.env.XHS_END_DATE
const force = process.env.XHS_FORCE === '1'

function parseDateArgument(value, name) {
  if (!value) return ''
  const match = /^(\d{4})-(\d{2})-(\d{2})$/.exec(value)
  if (!match) throw new Error(name + ' 必须为 YYYY-MM-DD')
  const date = new Date(value + 'T00:00:00Z')
  if (Number.isNaN(date.getTime()) || date.toISOString().slice(0, 10) !== value) {
    throw new Error(name + ' 不是有效日期: ' + value)
  }
  return value
}

const normalizedStartDate = parseDateArgument(startDate, 'START_DATE')
const normalizedEndDate = parseDateArgument(endDate, 'END_DATE')
if (normalizedStartDate && normalizedEndDate && normalizedStartDate > normalizedEndDate) {
  throw new Error('START_DATE 不能晚于 END_DATE')
}

await useOrCreateTaskSpace(taskSpace)

await openOrReuseTab('https://creator.xiaohongshu.com/new/note-manager', { wait: true, timeout: 20000 })
await new Promise(r => setTimeout(r, 3000))

const locationResult = await cdp('Runtime.evaluate', {
  expression: 'location.href',
  returnByValue: true
})
const currentUrl = String(locationResult.result.value || '')
console.log('URL: ' + currentUrl)

if (currentUrl.includes('/login')) {
  console.log('=== NEED LOGIN ===')
  console.log('Handing off to user for login...')
  await handOffTaskSpace(taskSpace)
  console.log('Waiting for user to complete login...')
  console.log('Run this script again after login is complete.')
  process.exit(0)
}

let prevCount = -1
let stableRounds = 0
let allNotes = []
let fullyLoaded = false

for (let i = 0; i < 60; i++) {
  const result = await cdp('Runtime.evaluate', {
    expression: `(() => {
      const content = document.querySelector('.content');
      if (content) content.scrollTop = content.scrollHeight;
      const cards = document.querySelectorAll('.note-card');
      const notes = [];
      cards.forEach(card => {
        const timeEl = card.querySelector('.note-card__row--time');
        const titleEl = card.querySelector('.note-card__title');
        const noteIdMatch = card.outerHTML.match(/noteId&quot;:&quot;([a-f0-9]+)&quot;/);
        const coverImg = card.querySelector('.note-card__media img');
        notes.push({
          noteId: noteIdMatch ? noteIdMatch[1] : '',
          title: titleEl ? titleEl.textContent.trim() : '',
          date: timeEl ? timeEl.textContent.trim() : '',
          coverImg: coverImg ? coverImg.src : ''
        });
      });
      return JSON.stringify({ count: cards.length, notes: notes });
    })()`,
    returnByValue: true
  })

  const data = JSON.parse(result.result.value)
  console.log('Scroll ' + i + ': ' + data.count + ' notes')

  stableRounds = data.count === prevCount ? stableRounds + 1 : 0
  prevCount = data.count
  allNotes = data.notes
  if (stableRounds >= 2) {
    console.log('All notes loaded after two stable checks')
    fullyLoaded = true
    break
  }
  await new Promise(r => setTimeout(r, 2500))
}
if (!fullyLoaded) throw new Error('滚动 60 轮后列表仍未连续两次稳定；拒绝保存不完整结果')
if (allNotes.length === 0) {
  throw new Error('笔记管理页原始列表没有 note-card；页面看似已登录，拒绝静默保存空结果')
}

function noteDate(value) {
  const match = /\d{4}-\d{2}-\d{2}/.exec(value || '')
  return match ? match[0] : ''
}

allNotes = allNotes.filter(note => {
  const date = noteDate(note.date)
  if ((normalizedStartDate || normalizedEndDate) && !date) return false
  if (normalizedStartDate && date < normalizedStartDate) return false
  if (normalizedEndDate && date > normalizedEndDate) return false
  return true
})
allNotes.sort((a, b) => a.date.localeCompare(b.date))

const fs = await import('fs').then(m => m.default || m)
const path = await import('path').then(m => m.default || m)
const outputDir = path.dirname(output)
const tempOutput = path.join(outputDir, '.' + path.basename(output) + '.' + process.pid + '.' + Date.now() + '.tmp')
try {
  fs.writeFileSync(tempOutput, JSON.stringify(allNotes, null, 2), { flag: 'wx' })
  if (!force && fs.existsSync(output)) throw new Error('输出文件已存在，拒绝覆盖: ' + output)
  fs.renameSync(tempOutput, output)
} catch (error) {
  try { fs.unlinkSync(tempOutput) } catch (_) {}
  throw error
}

console.log('=== DONE: ' + allNotes.length + ' notes extracted ===')
allNotes.forEach((n, i) => {
  console.log('[' + (i + 1) + '] ' + n.date + ' | ' + n.title.substring(0, 35) + ' | ' + n.noteId)
})
SCRIPT_EOF
