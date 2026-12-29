/* Review existing values without estimating or changing physical measurements. */
(function () {
  'use strict';
  function bind(form, language) {
    const checks = Array.from(form.querySelectorAll('.packing-sync-item')).map(row => {
      const net = row.querySelector('[name="net_weight"]');
      const gross = row.querySelector('[name="gross_weight"]');
      const check = () => {
        gross.setCustomValidity('');
        if (net.value !== '' && gross.value !== '' && net.validity.valid && gross.validity.valid &&
            gross.valueAsNumber < net.valueAsNumber) {
          gross.setCustomValidity(language === 'ko'
            ? '총중량은 순중량 이상이어야 합니다. 실제 포장 중량을 확인해 주세요.'
            : 'Gross weight must be at least net weight. Check the actual packed weights.');
        }
      };
      for (const input of [net, gross]) {
        input.addEventListener('input', check);
        input.addEventListener('change', check);
      }
      check();
      return check;
    });
    let pending = false, blocked = false;
    form.addEventListener('submit', async event => {
      checks.forEach(check => check());
      if (!form.reportValidity()) { event.preventDefault(); return; }
      if (!form.dataset || !form.dataset.packingReview) return;
      event.preventDefault();
      if (pending || blocked) return;
      pending = true;
      const button = form.querySelector('button[type="submit"]');
      button.disabled = true;
      let notice = form.querySelector('[data-review-result]');
      if (!notice) {
        notice = document.createElement('p');
        notice.dataset.reviewResult = 'true';
        notice.setAttribute('role', 'alert');
        form.append(notice);
      }
      const ko = language === 'ko';
      const show = (text, label, href) => {
        notice.textContent = text + ' ';
        const link = document.createElement('a');
        link.textContent = label; link.href = href; notice.append(link);
      };
      try {
        const response = await fetch(form.action, {method: 'POST', body: new FormData(form)});
        const action = new URL(form.action);
        const destination = new URL(response.url || form.action, form.action);
        const savedPath = action.pathname.replace('/packing-sync/', '/edit-packing/');
        if (response.status === 401 || response.status === 403 || destination.pathname === '/login') {
          blocked = true;
          show(ko ? '로그인이 만료되었습니다. 입력 내용은 이 화면에 유지됩니다. 새 탭에서 로그인한 뒤 최신 비교를 확인하세요.'
            : 'Your session expired. Your entries remain here. Sign in in a new tab, then review the latest comparison.',
            ko ? '새 탭에서 로그인' : 'Sign in in a new tab',
            '/login?next=' + encodeURIComponent(action.pathname + action.search));
          const link = notice.querySelector('a');
          link.target = '_blank'; link.rel = 'noopener';
        } else if (response.ok && response.redirected && destination.origin === action.origin && destination.pathname === savedPath) {
          window.location.assign(response.url); return;
        } else if (response.status === 409) {
          blocked = true;
          show(ko ? '서류가 변경되었습니다. 입력한 중량은 이 화면에 남아 있습니다. 복사한 뒤 최신 비교를 다시 확인하세요.'
            : 'A document changed. Your entered weights remain here. Copy them, then review the latest comparison.',
            ko ? '최신 비교 열기' : 'Open latest comparison', form.action);
        } else if (response.status === 422) {
          notice.textContent = ko ? '포장 수치와 총중량·순중량을 다시 확인해 주세요. 입력 내용은 유지됩니다.'
            : 'Check all packing values and gross/net weights. Your entries are kept.';
        } else {
          blocked = true;
          show(ko ? '적용 결과를 확인하지 못했습니다. 다시 적용하기 전에 저장된 Packing List를 확인하세요.'
            : 'The result could not be confirmed. Check the saved Packing List before applying again.',
            ko ? 'Packing List 확인' : 'Check Packing List', form.action.replace('/packing-sync/', '/edit-packing/'));
        }
      } catch (error) {
        blocked = true;
        show(ko ? '연결이 끊겼습니다. 입력 내용은 유지됩니다. 다시 적용하기 전에 저장 결과를 확인하세요.'
          : 'The connection was lost. Your entries are kept. Check the saved result before applying again.',
          ko ? 'Packing List 확인' : 'Check Packing List', form.action.replace('/packing-sync/', '/edit-packing/'));
      } finally {
        pending = false; button.disabled = blocked;
      }
    });
  }
  if (typeof module !== 'undefined') module.exports = {bind};
  if (typeof document !== 'undefined') {
    document.querySelectorAll('[data-packing-review]').forEach(form => bind(form, form.dataset.reviewLang));
  }
})();
