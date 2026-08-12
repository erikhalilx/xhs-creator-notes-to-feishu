#!/bin/bash
# 02_extract_note_details.sh - 逐篇进入编辑页提取标题、正文、配图
# 用法: bash 02_extract_note_details.sh TASK_SPACE BATCH_SIZE ACCOUNT_NAME INPUT OUTPUT
#
# 关键设计:
# - 单标签页 CDP Page.navigate 导航（不新开标签，避免爆内存）
# - 分批处理，按 noteId 支持断点续传
# - 绝不点击保存/发布按钮，只读操作
# - 每篇间隔3秒规避风控

set -eu

usage() {
  echo "用法: $0 TASK_SPACE BATCH_SIZE ACCOUNT_NAME INPUT OUTPUT" >&2
  exit 2
}

[ "$#" -eq 5 ] || usage

TASK_SPACE=$1
BATCH_SIZE=$2
ACCOUNT_NAME=$3
INPUT=$4
OUTPUT=$5

[ -n "$TASK_SPACE" ] && [ -n "$ACCOUNT_NAME" ] && [ -n "$INPUT" ] && [ -n "$OUTPUT" ] || usage
if [ "$ACCOUNT_NAME" = "未知账号" ]; then
  echo "ACCOUNT_NAME 禁止使用“未知账号”" >&2
  exit 2
fi
case "$BATCH_SIZE" in
  ''|*[!0-9]*|0) echo "BATCH_SIZE 必须为正整数" >&2; exit 2 ;;
esac
if [ ! -f "$INPUT" ]; then
  echo "输入文件不存在: $INPUT" >&2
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
XHS_BATCH_SIZE=$BATCH_SIZE \
XHS_ACCOUNT_NAME=$ACCOUNT_NAME \
XHS_INPUT=$INPUT \
XHS_OUTPUT=$OUTPUT \
"$EGO_BROWSER_BIN" nodejs <<'SCRIPT_EOF'
const taskSpace = process.env.XHS_TASK_SPACE
const batchSize = Number.parseInt(process.env.XHS_BATCH_SIZE, 10)
const accountName = process.env.XHS_ACCOUNT_NAME
const input = process.env.XHS_INPUT
const output = process.env.XHS_OUTPUT
const metadataOutput = output + '.meta.json'

await useOrCreateTaskSpace(taskSpace)
const fs = await import('fs').then(m => m.default || m)
const path = await import('path').then(m => m.default || m)
const crypto = await import('crypto').then(m => m.default || m)

const inputBytes = fs.readFileSync(input)
const inputSha256 = crypto.createHash('sha256').update(inputBytes).digest('hex')
const expectedMetadata = { version: 1, accountName, inputSha256, taskSpace }
const notes = JSON.parse(inputBytes.toString('utf8'))
if (!Array.isArray(notes)) throw new Error('INPUT 必须包含 JSON 数组')
const noteIds = new Set()
for (const note of notes) {
  if (!note || typeof note.noteId !== 'string' || !note.noteId) {
    throw new Error('每条输入笔记都必须包含非空 noteId')
  }
  if (noteIds.has(note.noteId)) throw new Error('INPUT 包含重复 noteId: ' + note.noteId)
  noteIds.add(note.noteId)
}
console.log('Total notes to process: ' + notes.length)

function writeJsonAtomically(target, value) {
  const outputDir = path.dirname(target)
  const tempOutput = path.join(outputDir, '.' + path.basename(target) + '.' + process.pid + '.' + Date.now() + '.tmp')
  try {
    fs.writeFileSync(tempOutput, JSON.stringify(value, null, 2) + '\n', { flag: 'wx' })
    fs.renameSync(tempOutput, target)
  } catch (error) {
    try { fs.unlinkSync(tempOutput) } catch (_) {}
    throw error
  }
}

let results = []
if (fs.existsSync(output) || fs.existsSync(metadataOutput)) {
  if (!fs.existsSync(output) || !fs.existsSync(metadataOutput)) {
    throw new Error('已有 OUTPUT 与 metadata 必须同时存在')
  }
  const existingMetadata = JSON.parse(fs.readFileSync(metadataOutput, 'utf8'))
  if (JSON.stringify(existingMetadata) !== JSON.stringify(expectedMetadata)) {
    throw new Error('已有 OUTPUT metadata 与 accountName、input SHA256 或 taskSpace 不完全匹配')
  }
  results = JSON.parse(fs.readFileSync(output, 'utf8'))
  if (!Array.isArray(results)) throw new Error('已有 OUTPUT 必须包含 JSON 数组')
  console.log('Resuming: ' + results.length + ' successful results found')
} else {
  writeJsonAtomically(output, [])
  writeJsonAtomically(metadataOutput, expectedMetadata)
  console.log('Starting fresh')
}

const completedNoteIds = new Set()
for (const result of results) {
  if (!result || typeof result.noteId !== 'string' || !result.noteId) {
    throw new Error('已有 OUTPUT 包含缺少 noteId 的结果')
  }
  if (!noteIds.has(result.noteId)) {
    throw new Error('已有 OUTPUT 的 noteId 不属于当前 INPUT: ' + result.noteId)
  }
  if (completedNoteIds.has(result.noteId)) {
    throw new Error('已有 OUTPUT 包含重复 noteId: ' + result.noteId)
  }
  completedNoteIds.add(result.noteId)
}

const pendingNotes = notes.filter(note => !completedNoteIds.has(note.noteId))
const batch = pendingNotes.slice(0, batchSize)
console.log('Processing batch: ' + batch.length + ' of ' + pendingNotes.length + ' pending notes')

function saveResultsAtomically() {
  writeJsonAtomically(output, results)
}

const extractExpression = `(() => {
  const titleEl = document.querySelector('input[placeholder*="\\u6807\\u9898"]');
  const bodyEl = document.querySelector('.tiptap.ProseMirror');
  const images = [];
  const seenImageKeys = new Set();
  document.querySelectorAll('img').forEach(img => {
    const src = img.currentSrc || img.src || img.getAttribute('data-src') || '';
    try {
      const url = new URL(src, location.href);
      const hostParts = url.hostname.toLowerCase().split('.');
      if (hostParts.length !== 3 || hostParts[1] !== 'xhscdn' || hostParts[2] !== 'com' || !hostParts[0].startsWith('sns-na-i')) return;
      if (img.naturalWidth && img.naturalHeight && (img.naturalWidth < 200 || img.naturalHeight < 200)) return;
      const key = url.pathname.startsWith('/spectrum/') ? url.pathname.slice('/spectrum'.length) : url.pathname;
      if (!key || seenImageKeys.has(key)) return;
      seenImageKeys.add(key);
      images.push(url.href);
    } catch (_) {}
  });
  return JSON.stringify({
    title: titleEl ? titleEl.value : '',
    body: bodyEl ? bodyEl.innerText : '',
    images
  });
})()`

for (let batchIndex = 0; batchIndex < batch.length; batchIndex++) {
  const note = batch[batchIndex]
  const originalIndex = notes.findIndex(item => item.noteId === note.noteId)
  console.log('[' + (originalIndex + 1) + '/' + notes.length + '] ' + note.date + ' | ' + note.title.substring(0, 30))

  try {
    await cdp('Page.navigate', { url: 'https://creator.xiaohongshu.com/publish/update?id=' + encodeURIComponent(note.noteId) + '&noteType=normal' })
    await new Promise(r => setTimeout(r, 5000))

    const extractResult = await cdp('Runtime.evaluate', {
      expression: extractExpression,
      returnByValue: true
    })
    const data = JSON.parse(extractResult.result.value)

    if (data.body.length === 0) {
      console.log('  Body empty, retrying after 3s...')
      await new Promise(r => setTimeout(r, 3000))
      const retryResult = await cdp('Runtime.evaluate', {
        expression: extractExpression,
        returnByValue: true
      })
      const retryData = JSON.parse(retryResult.result.value)
      if (retryData.body.length > 0) {
        data.title = retryData.title
        data.body = retryData.body
        data.images = retryData.images
      }
    }

    if (data.body.length === 0) throw new Error('正文为空')

    const successfulResult = {
      accountName,
      noteId: note.noteId,
      title: data.title || note.title,
      date: note.date,
      body: data.body,
      images: data.images
    }
    results.push(successfulResult)
    try {
      saveResultsAtomically()
    } catch (error) {
      results.pop()
      throw error
    }
    completedNoteIds.add(note.noteId)
    console.log('  OK: body=' + data.body.length + ' chars imgs=' + data.images.length)
  } catch (error) {
    console.log('  ERROR: ' + error.message)
  }

  if (batchIndex < batch.length - 1) {
    await new Promise(r => setTimeout(r, 3000))
  }
}

await cdp('Page.navigate', { url: 'about:blank' })

const remaining = notes.filter(note => !completedNoteIds.has(note.noteId)).length
console.log('=== BATCH DONE: ' + completedNoteIds.size + '/' + notes.length + ' ===')
if (remaining > 0) {
  console.log('Run again to process next batch (' + remaining + ' noteIds remaining)')
} else {
  console.log('ALL NOTES PROCESSED')
}
SCRIPT_EOF
