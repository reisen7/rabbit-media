(function () {
  const AdminJobsPage = {
    props: {
      index: {
        type: Object,
        default: () => ({})
      },
      cacheJobs: {
        type: Object,
        default: () => ({})
      },
      indexText: {
        type: String,
        default: "startup"
      }
    },
    methods: {
      cacheStatus(key) {
        const job = this.cacheJobs && this.cacheJobs[key];
        if (!job) {
          return "idle";
        }
        return job.running ? `${job.ready || 0}/${job.total || 0}` : (job.status || "idle");
      }
    },
    template: `
      <section class="admin-list-panel">
        <div class="admin-panel-header">
          <div>
            <h2 class="h5 mb-1">任务状态</h2>
            <div class="small text-body-secondary">索引和批量缓存任务</div>
          </div>
        </div>
        <div class="admin-job-grid">
          <div class="admin-state-row">
            <span class="admin-state-label"><i class="bi bi-database"></i> 索引</span>
            <span class="badge" :class="index && index.building ? 'text-bg-info' : 'text-bg-success'">{{ indexText }}</span>
          </div>
          <div class="admin-state-row">
            <span class="admin-state-label"><i class="bi bi-badge-cc"></i> 字幕批处理</span>
            <span class="badge text-bg-secondary">{{ cacheStatus("subtitles") }}</span>
          </div>
          <div class="admin-state-row">
            <span class="admin-state-label"><i class="bi bi-stars"></i> AI 标签批处理</span>
            <span class="badge text-bg-secondary">{{ cacheStatus("aiTags") }}</span>
          </div>
        </div>
      </section>
    `
  };

  window.AdminPages = {
    ...(window.AdminPages || {}),
    AdminJobsPage
  };
})();
