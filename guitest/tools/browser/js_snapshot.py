"""Script JS injetado na página para construir a árvore de acessibilidade.

Por que DOM-walk em vez de `page.accessibility.snapshot()`:
  1. o snapshot nativo não devolve handles — não dá para agir sobre o que se viu;
  2. precisamos marcar o elemento no DOM (`data-gt-ref`) para que o ref vire um
     seletor real, serializável, reaproveitável no script de reprodução;
  3. precisamos controlar a filtragem (nós interativos + texto) para caber no
     orçamento de contexto do agente.
"""

SNAPSHOT_JS = r"""
(args) => {
  const maxNodes = args.maxNodes || 400;
  const offset   = args.offset || 0;
  const rootRef  = args.rootRef || null;
  const maxText  = args.maxText || 120;

  const root = rootRef
    ? document.querySelector('[data-gt-ref="' + rootRef + '"]')
    : document.body;

  if (!root) {
    return { error: 'root-not-found', nodes: [], total: 0, truncated: false, url: location.href };
  }

  // Refs são válidos apenas para o snapshot corrente.
  document.querySelectorAll('[data-gt-ref]').forEach(el => el.removeAttribute('data-gt-ref'));

  const INTERACTIVE = new Set([
    'link','button','textbox','searchbox','combobox','listbox','option','checkbox',
    'radio','switch','slider','spinbutton','menuitem','menuitemcheckbox',
    'menuitemradio','tab','treeitem','gridcell','columnheader'
  ]);
  const STRUCTURAL = new Set([
    'heading','dialog','alertdialog','alert','status','navigation','main','banner',
    'contentinfo','form','search','table','row','list','listitem','tabpanel',
    'article','region','progressbar','img'
  ]);

  function implicitRole(el) {
    const explicit = el.getAttribute('role');
    if (explicit) return explicit.trim().split(/\s+/)[0];
    const tag = el.tagName.toLowerCase();
    switch (tag) {
      case 'a':        return el.hasAttribute('href') ? 'link' : 'generic';
      case 'button':   return 'button';
      case 'summary':  return 'button';
      case 'select':   return el.multiple ? 'listbox' : 'combobox';
      case 'textarea': return 'textbox';
      case 'dialog':   return 'dialog';
      case 'nav':      return 'navigation';
      case 'main':     return 'main';
      case 'header':   return 'banner';
      case 'footer':   return 'contentinfo';
      case 'form':     return 'form';
      case 'table':    return 'table';
      case 'tr':       return 'row';
      case 'td':       return 'gridcell';
      case 'th':       return 'columnheader';
      case 'ul': case 'ol': return 'list';
      case 'li':       return 'listitem';
      case 'img':      return 'img';
      case 'option':   return 'option';
      case 'progress': return 'progressbar';
      case 'h1': case 'h2': case 'h3': case 'h4': case 'h5': case 'h6': return 'heading';
      case 'input': {
        const t = (el.getAttribute('type') || 'text').toLowerCase();
        if (t === 'hidden')   return 'none';
        if (t === 'checkbox') return 'checkbox';
        if (t === 'radio')    return 'radio';
        if (t === 'range')    return 'slider';
        if (t === 'number')   return 'spinbutton';
        if (t === 'search')   return 'searchbox';
        if (['submit','button','reset','image'].indexOf(t) >= 0) return 'button';
        return 'textbox';
      }
    }
    if (el.isContentEditable) return 'textbox';
    if (el.hasAttribute('onclick') || el.hasAttribute('tabindex')) return 'button';
    return 'generic';
  }

  function visible(el) {
    if (el.hasAttribute('aria-hidden') && el.getAttribute('aria-hidden') === 'true') return false;
    if (el.hasAttribute('hidden')) return false;
    const s = getComputedStyle(el);
    if (s.display === 'none' || s.visibility === 'hidden' || s.opacity === '0') return false;
    const r = el.getBoundingClientRect();
    if (r.width === 0 && r.height === 0) return false;
    return true;
  }

  function clean(s) {
    return (s || '').replace(/\s+/g, ' ').trim();
  }

  function accessibleName(el) {
    const aria = el.getAttribute('aria-label');
    if (aria) return clean(aria);

    const labelledBy = el.getAttribute('aria-labelledby');
    if (labelledBy) {
      const txt = labelledBy.split(/\s+/)
        .map(id => { const n = document.getElementById(id); return n ? n.innerText : ''; })
        .join(' ');
      if (clean(txt)) return clean(txt);
    }

    if (el.id) {
      try {
        const lab = document.querySelector('label[for="' + CSS.escape(el.id) + '"]');
        if (lab && clean(lab.innerText)) return clean(lab.innerText);
      } catch (e) { /* id inválido para seletor */ }
    }

    const wrapping = el.closest ? el.closest('label') : null;
    if (wrapping && wrapping !== el && clean(wrapping.innerText)) return clean(wrapping.innerText);

    const tag = el.tagName.toLowerCase();
    if (tag === 'input' || tag === 'textarea') {
      const ph = el.getAttribute('placeholder');
      if (ph) return clean(ph);
      const nm = el.getAttribute('name');
      if (nm) return clean(nm);
    }
    if (tag === 'img') {
      const alt = el.getAttribute('alt');
      if (alt !== null) return clean(alt);
    }
    const title = el.getAttribute('title');
    if (title) return clean(title);

    return clean(el.innerText).slice(0, maxText);
  }

  function stateOf(el, role) {
    const st = [];
    if (el.disabled || el.getAttribute('aria-disabled') === 'true') st.push('disabled');
    if (el.required || el.getAttribute('aria-required') === 'true') st.push('required');
    if (role === 'checkbox' || role === 'radio' || role === 'switch') {
      const checked = el.checked !== undefined
        ? el.checked
        : el.getAttribute('aria-checked') === 'true';
      st.push(checked ? 'checked' : 'unchecked');
    }
    const exp = el.getAttribute('aria-expanded');
    if (exp !== null) st.push(exp === 'true' ? 'expanded' : 'collapsed');
    const sel = el.getAttribute('aria-selected');
    if (sel === 'true') st.push('selected');
    if (el.getAttribute('aria-invalid') === 'true') st.push('invalid');
    if (el === document.activeElement) st.push('focused');
    return st;
  }

  function valueOf(el, role) {
    const tag = el.tagName.toLowerCase();
    if (tag === 'input') {
      const t = (el.getAttribute('type') || 'text').toLowerCase();
      if (['password'].indexOf(t) >= 0) return el.value ? '***' : '';
      if (['checkbox','radio','submit','button'].indexOf(t) >= 0) return '';
      return clean(el.value).slice(0, maxText);
    }
    if (tag === 'textarea') return clean(el.value).slice(0, maxText);
    if (tag === 'select') {
      const o = el.selectedOptions && el.selectedOptions[0];
      return o ? clean(o.textContent) : '';
    }
    if (role === 'link') return el.getAttribute('href') || '';
    return '';
  }

  // Seletor durável, usado pelo Coding Agent para gerar o script de reprodução.
  function stableSelector(el) {
    for (const attr of ['data-testid', 'data-test', 'data-cy', 'data-qa']) {
      const v = el.getAttribute(attr);
      if (v) return '[' + attr + '="' + v + '"]';
    }
    if (el.id && !/^\d/.test(el.id) && document.querySelectorAll('#' + CSS.escape(el.id)).length === 1) {
      return '#' + CSS.escape(el.id);
    }
    const name = el.getAttribute('name');
    if (name) {
      const sel = el.tagName.toLowerCase() + '[name="' + name + '"]';
      if (document.querySelectorAll(sel).length === 1) return sel;
    }
    // caminho CSS curto como último recurso
    const parts = [];
    let cur = el;
    while (cur && cur.nodeType === 1 && parts.length < 5) {
      let part = cur.tagName.toLowerCase();
      const parent = cur.parentElement;
      if (parent) {
        const sibs = Array.from(parent.children).filter(c => c.tagName === cur.tagName);
        if (sibs.length > 1) part += ':nth-of-type(' + (sibs.indexOf(cur) + 1) + ')';
      }
      parts.unshift(part);
      if (cur.id) { parts.unshift('#' + CSS.escape(cur.id)); break; }
      cur = parent;
    }
    return parts.join(' > ');
  }

  function directText(el) {
    let out = '';
    for (const n of el.childNodes) {
      if (n.nodeType === 3) out += n.nodeValue;
    }
    return clean(out);
  }

  const collected = [];
  let counter = 0;

  function walk(el, depth) {
    if (collected.length >= 4000) return;      // guarda-corpo absoluto
    if (el.nodeType !== 1) return;

    const tag = el.tagName.toLowerCase();
    if (['script','style','noscript','template','meta','link','head'].indexOf(tag) >= 0) return;
    if (!visible(el)) return;

    const role = implicitRole(el);
    const interesting = INTERACTIVE.has(role) || STRUCTURAL.has(role);
    let childDepth = depth;

    if (interesting) {
      counter += 1;
      const ref = 'ref_' + counter;
      el.setAttribute('data-gt-ref', ref);
      collected.push({
        ref: ref,
        depth: depth,
        role: role,
        name: accessibleName(el),
        value: valueOf(el, role),
        state: stateOf(el, role),
        tag: tag,
        stable: stableSelector(el),
        interactive: INTERACTIVE.has(role)
      });
      childDepth = depth + 1;
    } else {
      const txt = directText(el);
      if (txt.length > 1) {
        collected.push({
          ref: null, depth: depth, role: 'text',
          name: txt.slice(0, maxText), value: '', state: [],
          tag: tag, stable: '', interactive: false
        });
        childDepth = depth + 1;
      }
    }

    for (const child of el.children) walk(child, childDepth);
    if (el.shadowRoot) {
      for (const child of el.shadowRoot.children) walk(child, childDepth);
    }
  }

  walk(root, 0);

  const total = collected.length;
  const window_ = collected.slice(offset, offset + maxNodes);

  return {
    nodes: window_,
    total: total,
    offset: offset,
    truncated: offset + window_.length < total,
    url: location.href,
    title: document.title
  };
}
"""
