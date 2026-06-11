const { createApp } = Vue;
const {
  API,
  STORAGE_KEYS,
  TagChip,
  RecommendCard,
  VideoCard,
  formatDuration,
  formatSize,
  watchUrl,
  loadJsonStorage,
  saveJsonStorage,
  pushRecent
} = MediaLibrary;

createApp({
  components: {
    TagChip,
    RecommendCard,
    VideoCard
  },
  data() {
    const query = new URLSearchParams(window.location.search);
    const search = query.get("search") || "";
    return {
      health: null,
      videos: [],
      tags: [],
      recommendations: [],
      searchDraft: search,
      search,
      activeTag: query.get("tag") || "",
      tagsExpanded: false,
      videosLoading: false,
      videoError: "",
      reindexing: false,
      pagination: {
        page: Number(query.get("page") || 1),
        limit: 20,
        total: 0,
        totalPages: 0
      },
      tagCollapsedLimit: 32
    };
  },
  computed: {
    healthText() {
      if (!this.health) {
        return "连接中";
      }
      return `${this.health.framework || "fastapi"} · ${this.health.count || 0}`;
    },
    countText() {
      if (this.videosLoading) {
        return "加载中";
      }
      const tag = this.activeTag ? ` · ${this.activeTag}` : "";
      return `${this.pagination.total || 0} 个视频${tag}`;
    },
    resultText() {
      const page = this.pagination.totalPages ? `第 ${this.pagination.page}/${this.pagination.totalPages} 页` : "暂无分页";
      const search = this.search ? ` · 搜索 ${this.search}` : "";
      return `${page}${search}`;
    },
    visibleTags() {
      return this.tagsExpanded ? this.tags : this.tags.slice(0, this.tagCollapsedLimit);
    }
  },
  mounted() {
    this.loadHealth();
    this.loadTags();
    this.loadVideos(this.pagination.page);
    this.loadRecommendations();
  },
  methods: {
    formatDuration,
    formatSize,
    updateListUrl() {
      const query = new URLSearchParams();
      if (this.pagination.page > 1) {
        query.set("page", String(this.pagination.page));
      }
      if (this.search) {
        query.set("search", this.search);
      }
      if (this.activeTag) {
        query.set("tag", this.activeTag);
      }
      const next = query.toString() ? `/?${query.toString()}` : "/";
      window.history.replaceState({}, "", next);
      localStorage.setItem(STORAGE_KEYS.lastListUrl, next);
    },
    async loadHealth() {
      try {
        this.health = await API.json("/api/health");
      } catch {
        this.health = null;
      }
    },
    async loadVideos(page = 1) {
      this.videosLoading = true;
      this.videoError = "";
      const query = new URLSearchParams({
        page: String(page),
        limit: String(this.pagination.limit)
      });
      if (this.search) {
        query.set("search", this.search);
      }
      if (this.activeTag) {
        query.set("tag", this.activeTag);
      }

      try {
        const data = await API.json(`/api/videos?${query.toString()}`);
        this.videos = Array.isArray(data.videos) ? data.videos : [];
        this.pagination.page = data.page || page;
        this.pagination.total = data.total || 0;
        this.pagination.totalPages = data.totalPages || 0;
        this.updateListUrl();
      } catch (error) {
        this.videoError = error.message || "无法获取视频列表";
      } finally {
        this.videosLoading = false;
      }
    },
    async loadTags() {
      try {
        const data = await API.json("/api/tags?limit=180");
        this.tags = Array.isArray(data.tags) ? data.tags : [];
      } catch {
        this.tags = [];
      }
    },
    async loadRecommendations() {
      try {
        const watched = loadJsonStorage(STORAGE_KEYS.recent, []);
        const data = await API.json("/api/videos/recommend", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ watched, limit: 10 })
        });
        this.recommendations = Array.isArray(data.videos) ? data.videos : [];
      } catch {
        this.recommendations = [];
      }
    },
    async refreshLibrary() {
      await Promise.all([
        this.loadHealth(),
        this.loadTags(),
        this.loadVideos(this.pagination.page),
        this.loadRecommendations()
      ]);
    },
    async reindexLibrary() {
      this.reindexing = true;
      try {
        await API.json("/api/videos/reindex", { method: "POST" });
        await this.refreshLibrary();
      } catch (error) {
        this.videoError = error.message || "重建索引失败";
      } finally {
        this.reindexing = false;
      }
    },
    applySearch() {
      this.search = this.searchDraft;
      this.loadVideos(1);
    },
    clearSearch() {
      this.searchDraft = "";
      this.search = "";
      this.loadVideos(1);
    },
    setTag(tag) {
      this.activeTag = tag || "";
      this.loadVideos(1);
    },
    openVideo(video) {
      const currentListUrl = `${window.location.pathname}${window.location.search}`;
      localStorage.setItem(STORAGE_KEYS.lastListUrl, currentListUrl || "/");
      pushRecent(video);
      window.location.href = watchUrl(video);
    }
  }
}).mount("#app");
