(function () {
  const {
    formatDuration,
    formatSize,
    watchUrl,
    pushRecent
  } = MediaLibrary;

  const AdminVideosPage = {
    props: {
      requestApi: {
        type: Function,
        required: true
      }
    },
    emits: ["loading", "summary"],
    data() {
      return {
        videos: [],
        videosLoading: false,
        deleteLoading: false,
        pageError: "",
        searchDraft: "",
        search: "",
        pagination: {
          page: 1,
          limit: 50,
          total: 0,
          totalPages: 0
        },
        selectedVideoPaths: [],
        selected: null,
        statusModalOpen: false,
        status: {},
        statusLoading: false,
        statusMessage: "",
        actionBusy: false,
        subtitleLang: "auto",
        renameModalOpen: false,
        renameTarget: null,
        renameDraft: "",
        renameLoading: false,
        renameMessage: ""
      };
    },
    computed: {
      selectedVideoCount() {
        return this.selectedVideoPaths.length;
      },
      allVideosSelected() {
        return this.videos.length > 0 && this.videos.every((video) => this.selectedVideoPaths.includes(video.relativePath));
      },
      resultText() {
        const page = this.pagination.totalPages ? `第 ${this.pagination.page}/${this.pagination.totalPages} 页` : "暂无分页";
        const search = this.search ? ` · 搜索 ${this.search}` : "";
        return `${page}${search}`;
      }
    },
    mounted() {
      this.loadVideos(1);
    },
    beforeUnmount() {
      this.$emit("loading", false);
    },
    methods: {
      formatDuration,
      formatSize,
      setLoading(value) {
        this.videosLoading = value;
        this.$emit("loading", value);
      },
      async refresh() {
        await this.loadVideos(this.pagination.page);
        if (this.selected) {
          await this.loadVideoStatus();
        }
      },
      async loadVideos(page = 1) {
        this.setLoading(true);
        this.pageError = "";
        const query = new URLSearchParams({
          page: String(page),
          limit: String(this.pagination.limit)
        });
        if (this.search) {
          query.set("search", this.search);
        }
        try {
          const data = await this.requestApi(`/api/admin/videos?${query.toString()}`);
          this.videos = Array.isArray(data.videos) ? data.videos : [];
          this.pagination.page = data.page || page;
          this.pagination.total = data.total || 0;
          this.pagination.totalPages = data.totalPages || 0;
          this.selectedVideoPaths = this.selectedVideoPaths.filter((path) => this.videos.some((video) => video.relativePath === path));
          if (!this.selected && this.videos.length) {
            this.selected = this.videos[0];
          }
          this.$emit("summary", {
            videosTotal: this.pagination.total,
            trashTotal: data.trash && typeof data.trash.total === "number" ? data.trash.total : undefined,
            index: data.index || {},
            cacheJobs: data.cacheJobs || {}
          });
        } catch (error) {
          this.pageError = error.message || "无法获取视频列表";
        } finally {
          this.setLoading(false);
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
      openStatusModal(video) {
        this.selected = video;
        this.status = {};
        this.statusMessage = "";
        this.statusModalOpen = true;
        this.loadVideoStatus();
      },
      closeStatusModal() {
        this.statusModalOpen = false;
        this.statusMessage = "";
      },
      openRenameModal(video) {
        this.renameTarget = video;
        this.renameDraft = video ? video.name : "";
        this.renameMessage = "";
        this.renameModalOpen = true;
        this.$nextTick(() => {
          const input = this.$refs.renameInputRef;
          if (input) {
            input.focus();
            input.select();
          }
        });
      },
      closeRenameModal() {
        this.renameModalOpen = false;
        this.renameTarget = null;
        this.renameDraft = "";
        this.renameMessage = "";
      },
      async confirmRename() {
        if (!this.renameTarget || !this.renameDraft || this.renameDraft === this.renameTarget.name) {
          return;
        }
        this.renameLoading = true;
        this.renameMessage = "";
        try {
          const data = await this.requestApi("/api/admin/videos/rename", {
            method: "POST",
            body: JSON.stringify({
              relativePath: this.renameTarget.relativePath,
              newName: this.renameDraft
            })
          });
          const updated = data && data.video;
          if (updated) {
            const idx = this.videos.findIndex((v) => v.relativePath === this.renameTarget.relativePath);
            if (idx !== -1) {
              this.videos[idx] = { ...this.videos[idx], name: updated.name };
            }
            if (this.selected && this.selected.relativePath === this.renameTarget.relativePath) {
              this.selected = { ...this.selected, name: updated.name };
            }
            this.renameMessage = "重命名成功";
            setTimeout(() => { this.closeRenameModal(); }, 800);
          }
        } catch (error) {
          this.renameMessage = error.message || "重命名失败";
        } finally {
          this.renameLoading = false;
        }
      },
      isVideoSelected(video) {
        return Boolean(video && this.selectedVideoPaths.includes(video.relativePath));
      },
      toggleVideoSelection(video) {
        if (!video) {
          return;
        }
        const path = video.relativePath;
        if (this.selectedVideoPaths.includes(path)) {
          this.selectedVideoPaths = this.selectedVideoPaths.filter((item) => item !== path);
          return;
        }
        this.selectedVideoPaths = [...this.selectedVideoPaths, path];
      },
      toggleVideoPageSelection() {
        const pagePaths = this.videos.map((video) => video.relativePath);
        if (this.allVideosSelected) {
          this.selectedVideoPaths = this.selectedVideoPaths.filter((path) => !pagePaths.includes(path));
          return;
        }
        this.selectedVideoPaths = Array.from(new Set([...this.selectedVideoPaths, ...pagePaths]));
      },
      async deleteVideo(video) {
        if (!video) {
          return;
        }
        await this.deleteVideos([video.relativePath]);
      },
      async deleteSelectedVideos() {
        await this.deleteVideos(this.selectedVideoPaths);
      },
      async deleteVideos(paths) {
        const targets = Array.from(new Set((paths || []).filter(Boolean)));
        if (!targets.length || !window.confirm(`确定将 ${targets.length} 个视频移入回收站？`)) {
          return;
        }
        this.deleteLoading = true;
        this.pageError = "";
        try {
          const data = await this.requestApi("/api/admin/videos/delete", {
            method: "POST",
            body: JSON.stringify({ files: targets })
          });
          this.selectedVideoPaths = this.selectedVideoPaths.filter((path) => !targets.includes(path));
          if (this.selected && targets.includes(this.selected.relativePath)) {
            this.selected = null;
            this.statusModalOpen = false;
            this.status = {};
          }
          this.$emit("summary", {
            trashTotal: data.trash && typeof data.trash.total === "number" ? data.trash.total : undefined,
            index: data.index || undefined
          });
          await this.loadVideos(this.pagination.page);
          if (!this.videos.length && this.pagination.page > 1) {
            await this.loadVideos(Math.max(1, this.pagination.page - 1));
          }
          this.applyActionErrors(data, "已移入回收站");
        } catch (error) {
          this.pageError = error.message || "删除失败";
        } finally {
          this.deleteLoading = false;
        }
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
          this.status = await this.requestApi(`/api/admin/videos/status?${query.toString()}`);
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
          await this.requestApi(url, {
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
      openWatch(video) {
        if (!video) {
          return;
        }
        pushRecent(video);
        window.open(watchUrl(video), "_blank", "noopener");
      },
      applyActionErrors(data, successMessage) {
        const errors = Array.isArray(data && data.errors) ? data.errors : [];
        if (errors.length) {
          this.pageError = `${successMessage}，${errors.length} 个项目失败`;
        }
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
    },
    template: ""
  };

  const _promise = fetch("/admin/pages/videos.html")
    .then(function (r) { if (!r.ok) { throw new Error("videos template load failed"); } return r.text(); })
    .then(function (html) { AdminVideosPage.template = html; });

  window.AdminPages = {
    ...(window.AdminPages || {}),
    AdminVideosPage: AdminVideosPage,
    _promises: [...(window.AdminPages && window.AdminPages._promises || []), _promise]
  };
})();
