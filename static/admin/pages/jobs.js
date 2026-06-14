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
    template: ""
  };

  const _promise = fetch("/admin/pages/jobs.html")
    .then(function (r) { if (!r.ok) { throw new Error("jobs template load failed"); } return r.text(); })
    .then(function (html) { AdminJobsPage.template = html; });

  window.AdminPages = {
    ...(window.AdminPages || {}),
    AdminJobsPage: AdminJobsPage,
    _promises: [...(window.AdminPages && window.AdminPages._promises || []), _promise]
  };
})();
