import { CommentRender } from './types';

const ESCAPES: Record<string, string> = { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' };

function escapeHtml(text: string): string {
  return text.replace(/[&<>"']/g, (c) => ESCAPES[c]);
}

/**
 * Comment markup: **bold**, _italic_, `code`, [label](https://…), @mentions and line breaks.
 * The body is escaped first; only the fixed tags below are produced, and links must be http(s).
 */
const commentRender: CommentRender = (body) => {
  const slots: string[] = [];
  const stash = (fragment: string): string => `\u0000${slots.push(fragment) - 1}\u0000`;
  let html = escapeHtml(body.replace(/\0/g, ''));
  html = html.replace(/\[([^\]\n]{1,120})\]\((https?:\/\/[^\s)]{1,500})\)/g, (_m, label: string, url: string) =>
    stash(`<a href="${url}" rel="noopener noreferrer nofollow" target="_blank">${label}</a>`),
  );
  html = html.replace(/`([^`\n]{1,200})`/g, (_m, code: string) => stash(`<code>${code}</code>`));
  html = html.replace(/\*\*([^*\n]{1,200})\*\*/g, '<strong>$1</strong>');
  html = html.replace(/(^|[\s(])_([^_\n]{1,200})_(?=$|[\s).,!?])/g, '$1<em>$2</em>');
  html = html.replace(/(^|\s)@([a-z0-9._-]{2,40})/gi, '$1<span class="mention">@$2</span>');
  html = html.replace(/\r?\n/g, '<br>');
  return html.replace(/\u0000(\d+)\u0000/g, (_m, i: string) => slots[Number(i)]);
};

export default commentRender;
