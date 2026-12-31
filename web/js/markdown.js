/**
 * SpideyMarkdown — Safe, XSS-resistant Markdown & code-block renderer.
 * Uses a single-pass tokenizer for syntax highlighting so generated HTML tags
 * are never re-scanned or corrupted, and escapes all untrusted text.
 */
(function (global) {
  'use strict';

  function escapeHtml(str) {
    return String(str)
      .replace(/&/g, '&amp;')
      .replace(/</g, '&lt;')
      .replace(/>/g, '&gt;')
      .replace(/"/g, '&quot;')
      .replace(/'/g, '&#39;');
  }

  const KEYWORDS = new Set([
    // Java / C-family / JS / TS
    'abstract', 'assert', 'async', 'await', 'boolean', 'break', 'byte', 'case',
    'catch', 'char', 'class', 'const', 'continue', 'default', 'do', 'double',
    'else', 'enum', 'export', 'extends', 'false', 'final', 'finally', 'float',
    'for', 'from', 'function', 'goto', 'if', 'implements', 'import', 'instanceof',
    'int', 'interface', 'let', 'long', 'native', 'new', 'null', 'package',
    'private', 'protected', 'public', 'return', 'short', 'static', 'strictfp',
    'super', 'switch', 'synchronized', 'this', 'throw', 'throws', 'transient',
    'true', 'try', 'typeof', 'undefined', 'var', 'void', 'volatile', 'while',
    // Python
    'and', 'as', 'def', 'del', 'elif', 'except', 'False', 'global', 'in', 'is',
    'lambda', 'None', 'nonlocal', 'not', 'or', 'pass', 'raise', 'True', 'with',
    'yield',
    // SQL (common uppercase)
    'SELECT', 'FROM', 'WHERE', 'INSERT', 'INTO', 'VALUES', 'UPDATE', 'SET',
    'DELETE', 'CREATE', 'TABLE', 'JOIN', 'LEFT', 'RIGHT', 'INNER', 'ON',
    'GROUP', 'BY', 'ORDER', 'LIMIT', 'AS', 'AND', 'OR', 'NOT', 'NULL'
  ]);

  function highlightCode(rawCode, lang) {
    const source = String(rawCode || '');
    const normalizedLang = String(lang || '').toLowerCase();

    try {
      // Single-pass left-to-right tokenizer over raw unescaped source code.
      // Because each matched token is escaped once and wrapped in <span> without
      // re-scanning emitted HTML, attributes like class="tok-..." can never be corrupted.
      const tokenRegex = normalizedLang === 'html' || normalizedLang === 'xml'
        ? /(<!--[\s\S]*?-->)|(<\/?[a-zA-Z0-9:-]+)|(\s[a-zA-Z0-9:-]+)(?==)|("(?:\\.|[^"\\\n])*"|'(?:\\.|[^'\\\n])*')|(\/?>)/g
        : /(\/\*[\s\S]*?\*\/|\/\/[^\n]*|#[^\n]*)|("""[\s\S]*?"""|'''[\s\S]*?'''|"(?:\\.|[^"\\\n])*"|'(?:\\.|[^'\\\n])*'|`(?:\\.|[^`\\\n])*`)|\b(\d+(?:\.\d+)?(?:[eE][+-]?\d+)?[fFdDlL]?)\b|\b([A-Za-z_][A-Za-z0-9_]*)\b/g;

      let out = '';
      let lastIndex = 0;
      let match;

      while ((match = tokenRegex.exec(source)) !== null) {
        if (match.index > lastIndex) {
          out += escapeHtml(source.slice(lastIndex, match.index));
        }

        const token = match[0];
        if (normalizedLang === 'html' || normalizedLang === 'xml') {
          if (match[1]) {
            out += `<span class="tok-com">${escapeHtml(token)}</span>`;
          } else if (match[2] || match[5]) {
            out += `<span class="tok-kw">${escapeHtml(token)}</span>`;
          } else if (match[3]) {
            out += `<span class="tok-num">${escapeHtml(token)}</span>`;
          } else if (match[4]) {
            out += `<span class="tok-str">${escapeHtml(token)}</span>`;
          } else {
            out += escapeHtml(token);
          }
        } else {
          if (match[1]) {
            out += `<span class="tok-com">${escapeHtml(token)}</span>`;
          } else if (match[2]) {
            out += `<span class="tok-str">${escapeHtml(token)}</span>`;
          } else if (match[3]) {
            out += `<span class="tok-num">${escapeHtml(token)}</span>`;
          } else if (match[4]) {
            if (KEYWORDS.has(token)) {
              out += `<span class="tok-kw">${escapeHtml(token)}</span>`;
            } else {
              out += escapeHtml(token);
            }
          } else {
            out += escapeHtml(token);
          }
        }

        lastIndex = tokenRegex.lastIndex;
      }

      if (lastIndex < source.length) {
        out += escapeHtml(source.slice(lastIndex));
      }
      return out;
    } catch (_) {
      return escapeHtml(source);
    }
  }

  function buildCodeBlockHtml(lang, code, idx) {
    const cleanLang = (lang || 'code').trim() || 'code';
    const safeLang = escapeHtml(cleanLang);
    const rawCode = String(code || '').replace(/\n$/, '');
    const highlighted = highlightCode(rawCode, cleanLang);
    return (
      `<div class="md-code-wrap" data-code-index="${idx}">` +
        `<div class="md-code-head">` +
          `<span class="md-code-lang">${safeLang}</span>` +
          `<button type="button" class="md-copy-code" data-copy-code="${idx}">Copy code</button>` +
        `</div>` +
        `<pre class="md-pre"><code>${highlighted}</code></pre>` +
      `</div>`
    );
  }

  function formatInline(escaped) {
    let text = escaped;
    const inlineCodes = [];
    text = text.replace(/`([^`]+)`/g, (_, code) => {
      inlineCodes.push(`<code class="md-inline-code">${code}</code>`);
      return `\u0002CODE${inlineCodes.length - 1}\u0002`;
    });

    text = text.replace(/\[([^\]]+)\]\((https?:\/\/[^\s)]+)\)/g, (_, label, url) => {
      return `<a class="md-link" href="${url}" target="_blank" rel="noopener noreferrer">${label}</a>`;
    });

    text = text.replace(/\*\*([^*]+)\*\*/g, '<strong>$1</strong>');
    text = text.replace(/\*([^*]+)\*/g, '<em>$1</em>');
    text = text.replace(/\u0002CODE(\d+)\u0002/g, (_, idx) => inlineCodes[Number(idx)]);
    return text;
  }

  function stripInternalReasoning(rawText) {
    return String(rawText || '')
      .replace(/<think>[\s\S]*?<\/think>/gi, '')
      .replace(/<think>[\s\S]*$/gi, '')
      .trim();
  }

  function renderMarkdown(rawText) {
    const source = stripInternalReasoning(rawText).replace(/\r\n/g, '\n');
    const codeBlocks = [];

    // 1. Extract complete fenced code blocks
    let withPlaceholders = source.replace(/```([a-zA-Z0-9_+-]*)[ \t]*\n([\s\S]*?)```/g, (_, lang, code) => {
      const idx = codeBlocks.length;
      codeBlocks.push(buildCodeBlockHtml(lang, code, idx));
      return `\n\u0000BLOCK${idx}\u0000\n`;
    });

    // 2. Handle an unclosed trailing code fence safely during streaming
    withPlaceholders = withPlaceholders.replace(/```([a-zA-Z0-9_+-]*)[ \t]*\n([\s\S]*)$/, (_, lang, code) => {
      const idx = codeBlocks.length;
      codeBlocks.push(buildCodeBlockHtml(lang, code, idx));
      return `\n\u0000BLOCK${idx}\u0000\n`;
    });

    const lines = withPlaceholders.split('\n');
    const html = [];
    let inUl = false;
    let inOl = false;

    const closeLists = () => {
      if (inUl) { html.push('</ul>'); inUl = false; }
      if (inOl) { html.push('</ol>'); inOl = false; }
    };

    for (const line of lines) {
      const trimmed = line.trim();
      const blockMatch = trimmed.match(/^\u0000BLOCK(\d+)\u0000$/);
      if (blockMatch) {
        closeLists();
        html.push(codeBlocks[Number(blockMatch[1])]);
        continue;
      }

      if (!trimmed) {
        closeLists();
        continue;
      }

      const heading = trimmed.match(/^(#{1,3})\s+(.+)$/);
      if (heading) {
        closeLists();
        const level = heading[1].length + 1;
        html.push(`<h${level} class="md-h">${formatInline(escapeHtml(heading[2]))}</h${level}>`);
        continue;
      }

      if (trimmed.startsWith('> ')) {
        closeLists();
        html.push(`<blockquote class="md-quote">${formatInline(escapeHtml(trimmed.slice(2)))}</blockquote>`);
        continue;
      }

      const ul = trimmed.match(/^[-*]\s+(.+)$/);
      if (ul) {
        if (inOl) { html.push('</ol>'); inOl = false; }
        if (!inUl) { html.push('<ul class="md-list">'); inUl = true; }
        html.push(`<li>${formatInline(escapeHtml(ul[1]))}</li>`);
        continue;
      }

      const ol = trimmed.match(/^\d+\.\s+(.+)$/);
      if (ol) {
        if (inUl) { html.push('</ul>'); inUl = false; }
        if (!inOl) { html.push('<ol class="md-list">'); inOl = true; }
        html.push(`<li>${formatInline(escapeHtml(ol[1]))}</li>`);
        continue;
      }

      closeLists();
      html.push(`<p class="md-p">${formatInline(escapeHtml(line))}</p>`);
    }

    closeLists();
    return html.join('');
  }

  global.SpideyMarkdown = { render: renderMarkdown, highlightCode, escapeHtml };
})(window);
