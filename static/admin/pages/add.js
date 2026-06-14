(function () {
  const { formatSize } = MediaLibrary;

  const IMPORT_MODES = [
    { key: "upload", label: "文件上传", icon: "bi-upload" },
    { key: "magnet", label: "磁力下载", icon: "bi-magnet" },
    { key: "parse", label: "页面解析", icon: "bi-globe2" }
  ];

  function formatSpeed(bytesPerSecond) {
    if (!bytesPerSecond || bytesPerSecond < 0) return "0 B/s";
    if (bytesPerSecond < 1024) return bytesPerSecond.toFixed(0) + " B/s";
    if (bytesPerSecond < 1024 * 1024) return (bytesPerSecond / 1024).toFixed(1) + " KB/s";
    return (bytesPerSecond / (1024 * 1024)).toFixed(1) + " MB/s";
  }

  function formatDuration(seconds) {
    if (!seconds || seconds < 0) return "计算中…";
    if (seconds < 60) return Math.round(seconds) + "秒";
    if (seconds < 3600) return Math.floor(seconds / 60) + "分" + Math.round(seconds % 60) + "秒";
    var h = Math.floor(seconds / 3600);
    var m = Math.floor((seconds % 3600) / 60);
    return h + "小时" + m + "分";
  }

  function formatTime(isoString) {
    if (!isoString) return "";
    try {
      var d = new Date(isoString + (isoString.endsWith("Z") ? "" : "Z"));
      if (isNaN(d.getTime())) return "";
      var now = new Date();
      var diff = now - d;
      if (diff < 60000) return "刚刚";
      if (diff < 3600000) return Math.floor(diff / 60000) + "分钟前";
      if (diff < 86400000) return Math.floor(diff / 3600000) + "小时前";
      return d.toLocaleDateString("zh-CN", { month: "short", day: "numeric", hour: "2-digit", minute: "2-digit" });
    } catch (e) {
      return "";
    }
  }

  function displayTorrentFolder(path, name) {
    var value = String(path || "").replace(/\\/g, "/");
    var fileName = String(name || "").replace(/\\/g, "/");
    if (!value || value === fileName) return "";
    if (fileName && value.endsWith("/" + fileName)) {
      value = value.slice(0, value.length - fileName.length - 1);
    }
    return value.replace(/^\/+|\/+$/g, "");
  }

  function isSimpleMagnetLink(value) {
    var link = String(value || "").trim().toLowerCase();
    return link.indexOf("magnet:?") === 0 && link.indexOf("xt=urn:btih:") !== -1;
  }

  const AdminAddPage = {
    props: {
      requestApi: {
        type: Function,
        required: true
      }
    },
    emits: ["loading", "summary"],
    data() {
      return {
        modes: IMPORT_MODES,
        activeMode: "upload",
        targetDir: "imports",
        pageError: "",
        message: "",
        loading: false,
        uploadFile: null,
        uploadProgressName: "",
        magnet: "",
        magnetTrackers: "",
        parsingMagnet: false,
        magnetName: "",
        magnetTotalSize: 0,
        magnetTrackerCount: 0,
        magnetFiles: [],
        selectedMagnetFiles: [],
        trackerSources: [],
        newTrackerUrl: "",
        refreshingTrackers: false,
        pageUrl: "",
        parsedCandidates: [],
        selectedCandidateUrl: "",
        jobs: [],
        autoRefresh: false,
        _refreshTimer: null
      };
    },
    computed: {
      selectedMagnetCount() {
        return this.selectedMagnetFiles.length;
      }
    },
    mounted() {
      this.loadJobs();
      this.loadTrackerSources();
      this.startAutoRefresh();
    },
    beforeUnmount() {
      this.stopAutoRefresh();
      this.$emit("loading", false);
    },
    methods: {
      formatSize,
      formatSpeed,
      formatDuration,
      formatTime,
      _getTrackerList() {
        if (!this.magnetTrackers) return [];
        return this.magnetTrackers.split("\n")
          .map(function(t) { return t.trim(); })
          .filter(function(t) { return t.length > 0; });
      },
      setLoading(value) {
        this.loading = value;
        this.$emit("loading", value);
      },
      async refresh() {
        await this.loadJobs();
      },
      switchMode(mode) {
        this.activeMode = mode;
        this.pageError = "";
        this.message = "";
      },
      onFileChange(event) {
        var files = event.target.files;
        this.uploadFile = files && files.length ? files[0] : null;
      },
      async uploadSelectedFile() {
        if (!this.uploadFile) {
          this.pageError = "请选择要上传的视频文件";
          return;
        }
        this.setLoading(true);
        this.pageError = "";
        this.message = "";
        this.uploadProgressName = this.uploadFile.name;
        var query = new URLSearchParams({
          filename: this.uploadFile.name,
          targetDir: this.targetDir || "imports"
        });
        try {
          var data = await this.requestApi("/api/admin/import/upload?" + query.toString(), {
            method: "POST",
            headers: { "Content-Type": "application/octet-stream" },
            body: this.uploadFile
          });
          this.message = "已上传：" + (data.item && data.item.relativePath ? data.item.relativePath : this.uploadFile.name);
          this.uploadFile = null;
          this.uploadProgressName = "";
          this.$emit("summary", data);
          await this.loadJobs(true);
        } catch (error) {
          this.pageError = error.message || "上传失败";
        } finally {
          this.setLoading(false);
        }
      },
      async parseMagnet() {
        if (!this.magnet.trim()) {
          this.pageError = "请输入磁力链接";
          return;
        }
        if (!isSimpleMagnetLink(this.magnet)) {
          this.pageError = "磁力链接格式不正确";
          return;
        }
        this.setLoading(true);
        this.parsingMagnet = true;
        this.pageError = "";
        this.message = "";
        this.magnetFiles = [];
        this.selectedMagnetFiles = [];
        this.magnetName = "";
        this.magnetTotalSize = 0;
        this.magnetTrackerCount = 0;
        try {
          var data = await this.requestApi("/api/admin/import/magnet/parse", {
            method: "POST",
            body: JSON.stringify({ magnet: this.magnet.trim(), trackers: this._getTrackerList() })
          });
          this.magnetName = data.name || "torrent";
          this.magnetTotalSize = data.totalSize || 0;
          this.magnetTrackerCount = Number(data.trackerCount || 0);
          this.magnetFiles = (data.files || []).map(function (f) {
            return {
              index: f.index,
              path: f.path,
              name: f.name,
              displayPath: displayTorrentFolder(f.path, f.name),
              size: f.size,
              isVideo: /\.(mp4|mkv|avi|mov|wmv|flv|webm|ts|m2ts|m4v|3gp|ogv|divx|xvid)$/i.test(f.name)
            };
          });
          // Auto-select all video files
          this.selectedMagnetFiles = this.magnetFiles.filter(function (f) { return f.isVideo; }).map(function (f) { return f.index; });
          this.message = this.magnetFiles.length
            ? ("找到 " + this.magnetFiles.length + " 个文件，已选中 " + this.selectedMagnetFiles.length + " 个视频，已应用 " + this.magnetTrackerCount + " 个 Tracker")
            : ("种子中没有文件，已应用 " + this.magnetTrackerCount + " 个 Tracker");
        } catch (error) {
          this.pageError = error.message || "磁力解析失败";
        } finally {
          this.setLoading(false);
          this.parsingMagnet = false;
        }
      },
      selectAllVideos() {
        this.selectedMagnetFiles = this.magnetFiles.filter(function (f) { return f.isVideo; }).map(function (f) { return f.index; });
      },
      deselectAll() {
        this.selectedMagnetFiles = [];
      },
      async submitMagnetWithSelection() {
        if (this.selectedMagnetFiles.length === 0) {
          this.pageError = "请至少选择一个文件";
          return;
        }
        if (!isSimpleMagnetLink(this.magnet)) {
          this.pageError = "磁力链接格式不正确";
          return;
        }
        await this.submitImport("/api/admin/import/magnet", {
          magnet: this.magnet.trim(),
          targetDir: this.targetDir || "imports",
          selectedIndices: this.selectedMagnetFiles,
          trackers: this._getTrackerList()
        }, "磁力下载任务已提交（" + this.selectedMagnetFiles.length + " 个文件）");
      },
      async submitMagnet() {
        if (!this.magnet.trim()) {
          this.pageError = "请输入磁力链接";
          return;
        }
        if (!isSimpleMagnetLink(this.magnet)) {
          this.pageError = "磁力链接格式不正确";
          return;
        }
        await this.submitImport("/api/admin/import/magnet", {
          magnet: this.magnet.trim(),
          targetDir: this.targetDir || "imports",
          trackers: this._getTrackerList()
        }, "磁力下载任务已提交");
      },
      async parsePage() {
        if (!this.pageUrl.trim()) {
          this.pageError = "请输入页面地址";
          return;
        }
        this.setLoading(true);
        this.pageError = "";
        this.message = "";
        this.parsedCandidates = [];
        this.selectedCandidateUrl = "";
        try {
          var data = await this.requestApi("/api/admin/import/page/parse", {
            method: "POST",
            body: JSON.stringify({ url: this.pageUrl.trim() })
          });
          this.parsedCandidates = Array.isArray(data.candidates) ? data.candidates : [];
          if (this.parsedCandidates.length) {
            this.selectedCandidateUrl = this.parsedCandidates[0].url;
          }
          this.message = this.parsedCandidates.length ? ("找到 " + this.parsedCandidates.length + " 个候选") : "没有找到可导入的视频或磁力链接";
        } catch (error) {
          this.pageError = error.message || "页面解析失败";
        } finally {
          this.setLoading(false);
        }
      },
      async importCandidate(candidate) {
        var item = candidate || this.parsedCandidates.find(function (value) { return value.url === this.selectedCandidateUrl; });
        if (!item) {
          this.pageError = "请选择一个候选";
          return;
        }
        if (item.type === "magnet") {
          await this.submitImport("/api/admin/import/magnet", {
            magnet: item.url,
            targetDir: this.targetDir || "imports",
            trackers: this._getTrackerList()
          }, "磁力下载任务已提交");
          return;
        }
        await this.submitImport("/api/admin/import/url", {
          url: item.url,
          targetDir: this.targetDir || "imports",
          filename: item.name || null,
          downloader: item.downloader || null
        }, "URL 下载任务已提交");
      },
      async submitImport(url, payload, successMessage) {
        this.setLoading(true);
        this.pageError = "";
        this.message = "";
        try {
          var data = await this.requestApi(url, {
            method: "POST",
            body: JSON.stringify(payload)
          });
          this.message = successMessage;
          await this.loadJobs(true);
          return data;
        } catch (error) {
          this.pageError = error.message || "提交失败";
          return null;
        } finally {
          this.setLoading(false);
        }
      },
      async loadJobs(quiet) {
        if (!quiet) {
          this.setLoading(true);
          this.pageError = "";
        }
        try {
          var data = await this.requestApi("/api/admin/import/jobs");
          this.jobs = Array.isArray(data.jobs) ? data.jobs : [];
          this.$emit("summary", data);
        } catch (error) {
          if (!quiet) {
            this.pageError = error.message || "无法获取导入任务";
          }
        } finally {
          if (!quiet) {
            this.setLoading(false);
          }
        }
      },
      startAutoRefresh() {
        if (this._refreshTimer) return;
        this.autoRefresh = true;
        this._refreshTimer = setInterval(function () {
          this.loadJobs(true);
        }.bind(this), 2500);
      },
      stopAutoRefresh() {
        this.autoRefresh = false;
        if (this._refreshTimer) {
          clearInterval(this._refreshTimer);
          this._refreshTimer = null;
        }
      },
      toggleAutoRefresh() {
        if (this.autoRefresh) {
          this.stopAutoRefresh();
        } else {
          this.startAutoRefresh();
        }
      },
      async pauseJob(jobId) {
        try {
          await this.requestApi("/api/admin/import/jobs/" + jobId + "/pause", { method: "POST" });
          await this.loadJobs(true);
        } catch (error) {
          this.pageError = error.message || "暂停失败";
        }
      },
      async resumeJob(jobId) {
        try {
          await this.requestApi("/api/admin/import/jobs/" + jobId + "/resume", { method: "POST" });
          await this.loadJobs(true);
        } catch (error) {
          this.pageError = error.message || "恢复失败";
        }
      },
      async cancelJob(jobId) {
        try {
          await this.requestApi("/api/admin/import/jobs/" + jobId + "/cancel", { method: "POST" });
          await this.loadJobs(true);
        } catch (error) {
          this.pageError = error.message || "取消失败";
        }
      },
      async removeJob(jobId) {
        try {
          await this.requestApi("/api/admin/import/jobs/" + jobId, { method: "DELETE" });
          await this.loadJobs(true);
        } catch (error) {
          this.pageError = error.message || "删除失败";
        }
      },
      async retryJob(job) {
        if (job.type === "magnet") {
          this.magnet = job.source || "";
          this.magnetTrackers = (job.trackers || []).join("\n");
          this.activeMode = "magnet";
          await this.submitMagnet();
        } else if (job.type === "url") {
          await this.submitImport("/api/admin/import/url", {
            url: job.source,
            targetDir: job.targetDir || this.targetDir || "imports",
            filename: job.filename || null
          }, "URL 下载任务已提交");
        }
      },
      async loadTrackerSources() {
        try {
          var data = await this.requestApi("/api/admin/import/trackers");
          this.trackerSources = Array.isArray(data.sources) ? data.sources : [];
        } catch (error) {
          console.error("loadTrackerSources", error);
        }
      },
      async addTrackerSource() {
        if (!this.newTrackerUrl) return;
        this.setLoading(true);
        this.pageError = "";
        try {
          await this.requestApi("/api/admin/import/trackers", {
            method: "POST",
            body: JSON.stringify({ url: this.newTrackerUrl })
          });
          this.newTrackerUrl = "";
          await this.loadTrackerSources();
        } catch (error) {
          this.pageError = error.message || "添加失败";
        } finally {
          this.setLoading(false);
        }
      },
      async removeTrackerSource(sourceId) {
        this.setLoading(true);
        try {
          await this.requestApi("/api/admin/import/trackers/" + sourceId, {
            method: "DELETE"
          });
          await this.loadTrackerSources();
        } catch (error) {
          this.pageError = error.message || "删除失败";
        } finally {
          this.setLoading(false);
        }
      },
      async refreshTrackerSources() {
        this.refreshingTrackers = true;
        this.pageError = "";
        try {
          var data = await this.requestApi("/api/admin/import/trackers/refresh", {
            method: "POST"
          });
          this.trackerSources = Array.isArray(data.sources) ? data.sources : [];
        } catch (error) {
          this.pageError = error.message || "刷新失败";
        } finally {
          this.refreshingTrackers = false;
        }
      },
      jobProgress(job) {
        if (job.progress != null) {
          var progress = Number(job.progress);
          if (isNaN(progress)) return 0;
          return Math.min(100, Math.max(0, progress));
        }
        return 0;
      },
      jobBadgeClass(status) {
        if (status === "completed") return "text-bg-success";
        if (status === "running") return "text-bg-info";
        if (status === "queued") return "text-bg-secondary";
        if (status === "failed") return "text-bg-danger";
        if (status === "paused") return "text-bg-warning";
        if (status === "cancelled") return "text-bg-dark";
        return "text-bg-secondary";
      },
      jobStatusLabel(status) {
        var labels = {
          queued: "排队中",
          running: "下载中",
          completed: "已完成",
          failed: "失败",
          paused: "已暂停",
          cancelled: "已取消"
        };
        return labels[status] || status;
      },
      jobErrorClass(job) {
        if (job.status === "failed") return "text-danger";
        return "";
      },
      candidateIcon(type) {
        return type === "magnet" ? "bi-magnet" : "bi-link-45deg";
      }
    },
    template: ""
  };

  var _promise = fetch("/admin/pages/add.html")
    .then(function (r) { if (!r.ok) { throw new Error("add template load failed"); } return r.text(); })
    .then(function (html) { AdminAddPage.template = html; });

  window.AdminPages = {
    ...(window.AdminPages || {}),
    AdminAddPage: AdminAddPage,
    _promises: [...(window.AdminPages && window.AdminPages._promises || []), _promise]
  };
})();
