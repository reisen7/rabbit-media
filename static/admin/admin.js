const { createApp } = Vue;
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
    key: "add",
    label: "视频添加",
    icon: "bi-plus-circle"
  },
  {
    key: "trash",
    label: "回收站",
    icon: "bi-trash3"
  },
  {
    key: "jobs",
    label: "任务状态",
    icon: "bi-activity"
  }
];

(function boot() {
  var pages = window.AdminPages || {};
  var promises = pages._promises || [];

  Promise.all(promises).then(function () {
    var AdminAddPage = pages.AdminAddPage;
    var AdminJobsPage = pages.AdminJobsPage;
    var AdminTrashPage = pages.AdminTrashPage;
    var AdminVideosPage = pages.AdminVideosPage;

createApp({
  components: {
    AdminAddPage,
    AdminJobsPage,
    AdminShell,
    AdminTrashPage,
    AdminUserMenu,
    AdminVideosPage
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
      pageLoading: {
        videos: false,
        add: false,
        trash: false,
        jobs: false
      },
      userMenuOpen: false,
      pageError: "",
      reindexing: false,
      videosTotal: 0,
      trashTotal: 0,
      index: {},
      cacheJobs: {},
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
    currentLoading() {
      return Boolean(this.pageLoading[this.activeMenu]);
    },
    indexText() {
      if (this.index && this.index.building) {
        return "building";
      }
      return this.index && this.index.lastBuiltAt ? "ready" : "startup";
    }
  },
  mounted() {
    if (this.token) {
      this.restoreSession();
    }
  },
  methods: {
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
      localStorage.removeItem(ADMIN_TOKEN_KEY);
    },
    switchMenu(menu) {
      this.activeMenu = menu;
      this.pageError = "";
      this.userMenuOpen = false;
    },
    toggleUserMenu() {
      if (!this.userMenuOpen) {
        this.passwordMessage = "";
      }
      this.userMenuOpen = !this.userMenuOpen;
    },
    setPageLoading(menu, value) {
      this.pageLoading = {
        ...this.pageLoading,
        [menu]: value
      };
    },
    async refresh() {
      this.pageError = "";
      const refName = `${this.activeMenu}Page`;
      const page = this.$refs[refName];
      if (page && typeof page.refresh === "function") {
        await page.refresh();
      }
    },
    async reindex() {
      this.reindexing = true;
      this.pageError = "";
      try {
        const data = await this.request("/api/admin/videos/reindex", { method: "POST" });
        this.applySummary(data);
        const videosPage = this.$refs.videosPage;
        if (videosPage && typeof videosPage.loadVideos === "function") {
          await videosPage.loadVideos(1);
        }
      } catch (error) {
        this.pageError = error.message || "重建索引失败";
      } finally {
        this.reindexing = false;
      }
    },
    applySummary(summary = {}) {
      if (typeof summary.videosTotal === "number") {
        this.videosTotal = summary.videosTotal;
      } else if (typeof summary.total === "number") {
        this.videosTotal = summary.total;
      }
      if (typeof summary.trashTotal === "number") {
        this.trashTotal = summary.trashTotal;
      } else if (summary.trash && typeof summary.trash.total === "number") {
        this.trashTotal = summary.trash.total;
      }
      if (summary.index) {
        this.index = summary.index;
      }
      if (summary.cacheJobs) {
        this.cacheJobs = summary.cacheJobs;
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
    cacheStatus(key) {
      const job = this.cacheJobs && this.cacheJobs[key];
      if (!job) {
        return "idle";
      }
      return job.running ? `${job.ready || 0}/${job.total || 0}` : (job.status || "idle");
    }
  }
}).mount("#admin-app");
  });
})();
