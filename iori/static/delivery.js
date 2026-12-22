/* Background export jobs are keyed by revision, independent of the open project. */
export function delivery({ $, api, sheet, task, esc, icon, current, ready, capabilities, toast }) {
  let timer,
    jobs = [];
  const names = { queued: '等待中', running: '正在制作', ready: '已完成', failed: '导出失败' };
  const wait = (j) => j.state === 'queued' || j.state === 'running';

  function renderList() {
    const box = $('joblist');
    if (!box || !$('sheet').open) return;
    if (!jobs.length) {
      box.textContent = '暂无任务。';
      return;
    }
    box.innerHTML = jobs
      .map(
        (j) =>
          '<article><strong>' +
          esc(j.title) +
          ' · v' +
          j.rev +
          '</strong><small>' +
          esc(j.name) +
          '</small>' +
          '<div class="row"><span>' +
          names[j.state] +
          (j.size ? ' · ' + (j.size / 1048576).toFixed(1) + ' MB' : '') +
          '</span><span class="grow"></span>' +
          (j.state === 'ready' ? '<a download href="/api/jobs/' + j.id + '/download">下载文件</a>' : '') +
          '<button class="border" data-remove="' +
          j.id +
          '">' +
          (wait(j) ? '取消' : '移除') +
          '</button></div>' +
          (j.error ? '<p class="muted">' + esc(j.error) + '</p>' : '') +
          '</article>',
      )
      .join('');
    box.querySelectorAll('[data-remove]').forEach(
      (b) =>
        (b.onclick = () =>
          task('更新任务', async () => {
            await api('/api/jobs/' + b.dataset.remove, null, 'DELETE');
            await refresh();
          })),
    );
  }
  async function refresh() {
    clearTimeout(timer);
    try {
      const result = await api('/api/jobs');
      const changed = JSON.stringify(jobs) !== JSON.stringify(result);
      jobs = result;
      $('jobs').hidden = !jobs.length;
      const active = jobs.filter(wait).length;
      $('jobs').textContent = active ? '制作中 · ' + active : '导出任务 · ' + jobs.length;
      if (changed) renderList();
      if (active || jobs.length) timer = setTimeout(refresh, active ? 2000 : 30000);
    } catch {
      timer = setTimeout(refresh, 7000);
    }
  }
  function openQueue() {
    sheet(
      '导出任务',
      '<p class="muted">制作时可以继续改谱或关闭网页。请保持本地服务运行，完成后一小时内下载文件。</p><div id="joblist"></div>',
    );
    renderList();
    refresh();
  }
  $('jobs').onclick = openQueue;
  $('export').onclick = () => {
    if (!ready()) return;
    const { id, rev, score } = current();
    const duet = score.settings.mode === 'duet';
    const cat = (label) => '<div class="category">' + label + '</div>';
    const row = (fmt, name, hint, height = 720) =>
      '<button class="download" data-fmt="' +
      fmt +
      '" data-height="' +
      height +
      '"><span>' +
      name +
      '<small>' +
      hint +
      '</small></span>' +
      icon('download') +
      '</button>';
    const bars = [Number($('first').value), Number($('last').value)];
    const excerpt =
      '<label class="row check"><input type="checkbox" id="excerpt" />仅导出第 ' +
      bars.join('–') +
      ' 小节的演奏</label>' +
      '<small class="muted">适用于 MP3、视频和 Blender 工程。包含所有声部，乐谱与作品包始终按整曲导出。</small>';
    let html =
      row('zip', '作品包 · ZIP', '钢琴谱、原曲估计谱、分谱（如有）、MIDI、MusicXML 与 MP3') +
      cat('钢琴改编') +
      row('pdf', '钢琴总谱', 'A4 矢量 PDF · 含演奏记号') +
      row('mid', '分手 MIDI', '力度、时值与踏板') +
      row('musicxml', 'MusicXML', '在制谱软件中继续编辑') +
      row('mp3', '钢琴试听', '立体声 MP3');
    if (duet)
      for (const [id, name] of [
        ['primo', '第一演奏者'],
        ['secondo', '第二演奏者'],
      ]) {
        html +=
          row(id + '-pdf', name + ' · PDF', '单人练习谱') +
          row(id + '-musicxml', name + ' · MusicXML', '单人可编辑分谱');
      }
    if (score.tracks?.length)
      html +=
        cat('原曲分析 · ' + score.tracks.length + ' 轨') +
        row('source-pdf', '原曲总谱 · PDF', '按输入音轨排版，自动识别结果需校对') +
        row('source-mid', '分轨 MIDI', '含原始轨道分配') +
        row('source-musicxml', '原曲 MusicXML', '保留每个声部');
    html +=
      cat('演奏可视化') +
      row('mp4', '落音视频 · 720p', '88 键与手部配色') +
      row('mp4', '落音视频 · 1080p', '全高清 MP4', 1080);
    if (capabilities.blender)
      html +=
        row('blend', 'Blender 工程', '可编辑镜头、琴键和指法动画 · 含音频', 1080) +
        row('blender', '3D 演奏 · 720p', '本机 Blender 渲染，长曲可能需数小时') +
        row('blender', '3D 演奏 · 1080p', '本机 Blender 渲染，建议先试短曲', 1080);
    else
      html +=
        '<p class="muted">安装 Blender 并设置 IORI_BLENDER_EXE 后，重启即可制作 3D 演奏与工程文件。</p>';
    html +=
      cat('跨设备继续编辑') +
      row('json', '工程快照 · JSON', '含参考名称、留言与音符，不含音频、密钥或历史版本');
    sheet('导出 · v' + rev, excerpt + html);
    for (const b of $('body').querySelectorAll('[data-fmt]'))
      b.onclick = () =>
        task('准备导出', async () => {
          const kind = b.dataset.fmt,
            height = +b.dataset.height;
          const base = '/api/projects/' + id;
          if (['mp3', 'mp4', 'blend', 'blender', 'zip'].includes(kind)) {
            const options = { rev, kind, height };
            if (kind !== 'zip' && $('excerpt').checked) options.bars = bars;
            const job = await api(base + '/jobs', options);
            jobs.unshift(job);
            openQueue();
            return;
          }
          const res = await api(base + '/export/' + kind + '?rev=' + rev, null, 'GET', true);
          const link = document.createElement('a');
          link.href = URL.createObjectURL(await res.blob());
          const parts = kind.split('-'),
            ext = parts.pop();
          link.download =
            score.title.replace(/[<>:"/\\|?*\x00-\x1f]/g, '-') +
            '-v' +
            rev +
            (parts.length ? '-' + parts[0] : '') +
            '.' +
            ext;
          link.click();
          setTimeout(() => URL.revokeObjectURL(link.href), 60000);
          toast('已生成 ' + link.download);
        });
  };
  refresh();
  return refresh;
}
