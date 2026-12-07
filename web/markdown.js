import MarkdownIt from './vendor/markdown-it.js';
import {escapeHTML} from './text-links.js';

const markdown = new MarkdownIt({html:false, linkify:true, breaks:true});
markdown.validateLink = href => /^https?:\/\//i.test(href);
markdown.linkify.set({fuzzyEmail:false});
markdown.renderer.rules.link_open = (tokens, index, options, env, renderer) => {
  const link = tokens[index];
  link.attrSet('class', 'journal-url');
  link.attrSet('target', '_blank');
  link.attrSet('rel', 'noopener noreferrer');
  return renderer.renderToken(tokens, index, options);
};
// Archived files have their own controls. Markdown content must not load external images.
markdown.renderer.rules.image = (tokens, index, options, env, renderer) =>
  escapeHTML(renderer.renderInlineAsText(tokens[index].children || [], options, env));

export function renderMarkdown(text) {
  return markdown.render(String(text ?? ''));
}
