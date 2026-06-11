const { createApp } = Vue;
const {
  formatDuration,
  formatSize,
  watchUrl,
  pushRecent
} = MediaLibrary;
const {
  AdminShell,
  AdminUserMenu
} = window.AdminLayout;

const ADMIN_TOKEN_KEY = "mediaLibrary.adminToken";
const ADMIN_MENU_ITEMS = [
  {
    key: "videos",
    label: "视频管理",
    icon: "bi-collection-play"
  },
  {
    key: "jobs",
    label: "任务状态",
    icon: "bi-activity"
  }
];

createApp({
  components: {
    AdminShell,
    AdminUserMenu
  },
  data() {
    return {
      token: localStorage.getItem(ADMIN_TOKEN_KEY) || "",
      user: null,
      loginForm: {
        username: "admin",
        password: ""
      },
      loginLoading: false,
      loginError: "",
      menuItems: ADMIN_MENU_ITEMS,
      activeMenu: "videos",
      userMenuOpen: false,
      statusModalOpen: false,
      videos: [],
      videosLoading: false,
      pageError: "",
      reindexing: false,
      searchDraft: "",
      search: "",
      pagination: {
        page: 1,
        limit: 50,
        total: 0,
        totalPages: 0
      },
      index: {},
      cacheJobs: {},
      selected: null,
      status: {},
      statusLoading: false,
      statusMessage: "",
      actionBusy: false,
      subtitleLang: "auto",
      passwordForm: {
        currentPassword: "",
        newPassword: ""
      },
      passwordLoading: false,
      passwordMessage: "",
      passwordOk: false
    };
  },
  computed: {
    authenticated() {
      return Boolean(this.user && this.token);
    },
    userLabel() {
      return this.user && this.user.username ? this.user.username : "admin";
    },
    activeMenuItem() {
      return this.menuItems.find((item) => item.key === this.activeMenu) || null;
    },
    activeMenuTitle() {
      return this.activeMenuItem ? this.activeMenuItem.label : "后台管理";
    },
    indexText() {
      if (this.index && this.index.building) {
        return "building";
      }
      return this.index && this.index.lastBuiltAt ? "ready" : "startup";
    },
    resultText() {
      const page = this.pagination.totalPages ? `第 ${this.pagination.page}/${this.pagination.totalPages} 页` : "暂无分页";
      const search = this.search ? ` · 搜索 ${this.search}` : "";
      return `${page}${search}`;
    }
  },
  mounted() {
    if (this.token) {
      this.restoreSession();
    }
  },
  methods: {
    formatDuration,
    formatSize,
    async request(url, options = {}) {
      const headers = new Headers(options.headers || {});
      if (this.token) {
        headers.set("Authorization", `Bearer ${this.token}`);
      }
      if (options.body && !headers.has("Content-Type")) {
        headers.set("Content-Type", "application/json");
      }
      const response = await fetch(url, { ...options, headers });
      const data = await response.json().catch(() => ({}));
      if (!response.ok) {
        if (response.status === 401) {
          this.clearSession();
        }
        throw new Error(data.details || data.error || `HTTP ${response.status}`);
      }
      return data;
    },
    async restoreSession() {
      try {
        const data = await this.request("/api/admin/me");
        this.user = data.user || null;
        await this.loadVideos(1);
      } catch {
        this.clearSession();
      }
    },
    async login() {
      this.loginLoading = true;
      this.loginError = "";
      try {
        const response = await fetch("/api/admin/login", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify(this.loginForm)
        });
        const data = await response.json().catch(() => ({}));
        if (!response.ok) {
          throw new Error(data.details || data.error || "登录失败");
        }
        this.token = data.token || "";
        this.user = data.user || null;
        localStorage.setItem(ADMIN_TOKEN_KEY, this.token);
        await this.loadVideos(1);
      } catch (error) {
        this.loginError = error.message || "登录失败";
      } finally {
        this.loginLoading = false;
      }
    },
    async logout() {
      try {
        await this.request("/api/admin/logout", { method: "POST" });
      } catch {
        // Local logout still clears stale sessions.
      }
      this.clearSession();
    },
    clearSession() {
      this.token = "";
      this.user = null;
      this.userMenuOpen = false;
      this.statusModalOpen = false;
      localStorage.removeItem(ADMIN_TOKEN_KEY);
    },
    switchMenu(menu) {
      this.activeMenu = menu;
      this.userMenuOpen = false;
    },
    toggleUserMenu() {
      if (!this.userMenuOpen) {
        this.passwordMessage = "";
      }
      this.userMenuOpen = !this.userMenuOpen;
    },
    closeStatusModal() {
      this.statusModalOpen = false;
      this.statusMessage = "";
    },
    openStatusModal(video) {
      this.selected = video;
      this.status = {};
      this.statusMessage = "";
      this.statusModalOpen = true;
      this.loadVideoStatus();
    },
    async refresh() {
      await this.loadVideos(this.pagination.page);
      if (this.selected) {
        await this.loadVideoStatus();
      }
    },
    async loadVideos(page = 1) {
      this.videosLoading = true;
      this.pageError = "";
      const query = new URLSearchParams({
        page: String(page),
        limit: String(this.pagination.limit)
      });
      if (this.search) {
        query.set("search", this.search);
      }
      try {
        const data = await this.request(`/api/admin/videos?${query.toString()}`);
        this.videos = Array.isArray(data.videos) ? data.videos : [];
        this.pagination.page = data.page || page;
        this.pagination.total = data.total || 0;
        this.pagination.totalPages = data.totalPages || 0;
        this.index = data.index || {};
        this.cacheJobs = data.cacheJobs || {};
        if (!this.selected && this.videos.length) {
          this.selected = this.videos[0];
        }
      } catch (error) {
        this.pageError = error.message || "无法获取视频列表";
      } finally {
        this.videosLoading = false;
      }
    },
    applySearch() {
      this.search = this.searchDraft;
      this.selected = null;
      this.status = {};
      this.loadVideos(1);
    },
    clearSearch() {
      this.searchDraft = "";
      this.search = "";
      this.selected = null;
      this.status = {};
      this.loadVideos(1);
    },
    async reindex() {
      this.reindexing = true;
      this.pageError = "";
      try {
        const data = await this.request("/api/admin/videos/reindex", { method: "POST" });
        this.index = data.index || {};
        await this.loadVideos(1);
      } catch (error) {
        this.pageError = error.message || "重建索引失败";
      } finally {
        this.reindexing = false;
      }
    },
    selectVideo(video) {
      this.openStatusModal(video);
    },
    async loadVideoStatus() {
      if (!this.selected) {
        return;
      }
      this.statusLoading = true;
      this.statusMessage = "";
      const query = new URLSearchParams({
        file: this.selected.relativePath,
        lang: this.subtitleLang
      });
      try {
        this.status = await this.request(`/api/admin/videos/status?${query.toString()}`);
      } catch (error) {
        this.statusMessage = error.message || "状态获取失败";
      } finally {
        this.statusLoading = false;
      }
    },
    async prepareTranscode() {
      await this.runVideoAction("/api/admin/videos/transcode/prepare", "转码任务已提交");
    },
    async prepareSubtitles() {
      await this.runVideoAction("/api/admin/videos/subtitles/prepare", "字幕任务已提交", {
        lang: this.subtitleLang
      });
    },
    async prepareAiTags() {
      await this.runVideoAction("/api/admin/videos/ai-tags", "AI 标签任务已提交");
    },
    async runVideoAction(url, message, extra = {}) {
      if (!this.selected) {
        return;
      }
      this.actionBusy = true;
      this.statusMessage = "";
      try {
        await this.request(url, {
          method: "POST",
          body: JSON.stringify({
            file: this.selected.relativePath,
            ...extra
          })
        });
        this.statusMessage = message;
        await this.loadVideoStatus();
      } catch (error) {
        this.statusMessage = error.message || "操作失败";
      } finally {
        this.actionBusy = false;
      }
    },
    async changePassword() {
      this.passwordLoading = true;
      this.passwordMessage = "";
      this.passwordOk = false;
      try {
        await this.request("/api/admin/password", {
          method: "POST",
          body: JSON.stringify(this.passwordForm)
        });
        this.passwordForm.currentPassword = "";
        this.passwordForm.newPassword = "";
        this.passwordOk = true;
        this.passwordMessage = "密码已更新";
        this.userMenuOpen = false;
      } catch (error) {
        this.passwordMessage = error.message || "修改失败";
      } finally {
        this.passwordLoading = false;
      }
    },
    openWatch(video) {
      if (!video) {
        return;
      }
      pushRecent(video);
      window.open(watchUrl(video), "_blank", "noopener");
    },
    cacheStatus(key) {
      const job = this.cacheJobs && this.cacheJobs[key];
      if (!job) {
        return "idle";
      }
      return job.running ? `${job.ready || 0}/${job.total || 0}` : (job.status || "idle");
    },
    statusText(status) {
      return status || "unknown";
    },
    badgeClass(status) {
      if (status === "ready" || status === "completed") {
        return "text-bg-success";
      }
      if (status === "processing" || status === "running") {
        return "text-bg-info";
      }
      if (status === "error" || status === "failed") {
        return "text-bg-danger";
      }
      return "text-bg-secondary";
    }
  }
}).mount("#admin-app");
