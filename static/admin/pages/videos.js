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
        subtitleLang: "auto"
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
    template: `
      <div class="admin-page-stack">
        <div v-if="pageError" class="alert alert-danger">{{ pageError }}</div>

        <section class="admin-list-panel">
          <div class="admin-panel-header">
            <div>
              <h2 class="h5 mb-1">视频管理</h2>
              <div class="small text-body-secondary">{{ resultText }}</div>
            </div>
            <form class="admin-search input-group input-group-sm" @submit.prevent="applySearch">
              <span class="input-group-text"><i class="bi bi-search"></i></span>
              <input v-model.trim="searchDraft" class="form-control" type="search" placeholder="文件名或路径" aria-label="搜索视频" />
              <button class="btn btn-outline-secondary" type="button" :disabled="!searchDraft && !search" @click="clearSearch" title="清空搜索">
                <i class="bi bi-x-lg"></i>
              </button>
              <button class="btn btn-outline-info" type="submit">搜索</button>
            </form>
          </div>

          <div v-if="!videosLoading && videos.length" class="admin-bulk-bar">
            <label class="form-check d-inline-flex align-items-center gap-2 mb-0">
              <input class="form-check-input mt-0" type="checkbox" :checked="allVideosSelected" @change="toggleVideoPageSelection" />
              <span class="small text-body-secondary">已选 {{ selectedVideoCount }}</span>
            </label>
            <button class="btn btn-outline-danger btn-sm" type="button" :disabled="!selectedVideoCount || deleteLoading" @click="deleteSelectedVideos">
              <i class="bi" :class="deleteLoading ? 'bi-hourglass-split' : 'bi-trash3'"></i>
              <span class="ms-1">移入回收站</span>
            </button>
          </div>

          <div v-if="videosLoading" class="p-4 text-center text-body-secondary">
            <div class="spinner-border spinner-border-sm me-2" role="status"></div>
            加载中
          </div>
          <div v-else-if="videos.length === 0" class="empty-panel">
            <i class="bi bi-collection-play"></i>
            <span>暂无视频</span>
          </div>
          <div v-else class="table-responsive admin-table-wrap">
            <table class="table table-hover align-middle admin-video-table mb-0">
              <thead>
                <tr>
                  <th class="admin-select-col">
                    <input class="form-check-input" type="checkbox" :checked="allVideosSelected" @change="toggleVideoPageSelection" aria-label="选择本页视频" />
                  </th>
                  <th>文件</th>
                  <th class="d-none d-xl-table-cell">格式</th>
                  <th class="d-none d-lg-table-cell">大小</th>
                  <th class="d-none d-xxl-table-cell">时长</th>
                  <th class="text-end">操作</th>
                </tr>
              </thead>
              <tbody>
                <tr v-for="video in videos" :key="video.relativePath" :class="{ 'table-active': selected && selected.relativePath === video.relativePath }">
                  <td class="admin-select-col">
                    <input class="form-check-input" type="checkbox" :checked="isVideoSelected(video)" @change="toggleVideoSelection(video)" aria-label="选择视频" />
                  </td>
                  <td class="admin-file-cell">
                    <button class="btn btn-link text-start p-0 admin-file-button" type="button" @click="openStatusModal(video)" :title="video.relativePath">
                      <span class="fw-semibold">{{ video.name }}</span>
                      <span class="small text-body-secondary">{{ video.relativePath }}</span>
                    </button>
                  </td>
                  <td class="d-none d-xl-table-cell">{{ video.extension }}</td>
                  <td class="d-none d-lg-table-cell">{{ formatSize(video.size) }}</td>
                  <td class="d-none d-xxl-table-cell">{{ formatDuration(video.duration) }}</td>
                  <td>
                    <div class="d-flex justify-content-end gap-2">
                      <button class="btn btn-outline-secondary btn-sm icon-btn" type="button" @click="openStatusModal(video)" title="查看状态">
                        <i class="bi bi-clipboard2-pulse"></i>
                      </button>
                      <button class="btn btn-outline-info btn-sm icon-btn" type="button" @click="openWatch(video)" title="播放">
                        <i class="bi bi-play-fill"></i>
                      </button>
                      <button class="btn btn-outline-danger btn-sm icon-btn" type="button" :disabled="deleteLoading" @click="deleteVideo(video)" title="移入回收站">
                        <i class="bi bi-trash3"></i>
                      </button>
                    </div>
                  </td>
                </tr>
              </tbody>
            </table>
          </div>
          <div class="admin-pagination">
            <button class="btn btn-outline-secondary btn-sm icon-btn" type="button" :disabled="pagination.page <= 1 || videosLoading" @click="loadVideos(pagination.page - 1)" title="上一页">
              <i class="bi bi-chevron-left"></i>
            </button>
            <span class="small text-body-secondary text-nowrap">{{ pagination.page }} / {{ pagination.totalPages || 1 }}</span>
            <button class="btn btn-outline-secondary btn-sm icon-btn" type="button" :disabled="pagination.page >= pagination.totalPages || videosLoading" @click="loadVideos(pagination.page + 1)" title="下一页">
              <i class="bi bi-chevron-right"></i>
            </button>
          </div>
        </section>

        <div v-if="statusModalOpen" class="admin-modal-backdrop" @click.self="closeStatusModal">
          <section class="admin-status-modal" role="dialog" aria-modal="true" aria-label="视频状态">
            <div class="admin-modal-header">
              <div class="min-w-0">
                <h2 class="h5 mb-1">视频状态</h2>
                <div class="small text-body-secondary text-truncate">{{ selected ? selected.relativePath : "" }}</div>
              </div>
              <button class="btn btn-outline-secondary btn-sm icon-btn" type="button" @click="closeStatusModal" title="关闭">
                <i class="bi bi-x-lg"></i>
              </button>
            </div>

            <div v-if="selected" class="admin-modal-body">
              <div class="admin-status-stack">
                <div class="admin-state-row">
                  <span class="admin-state-label"><i class="bi bi-cpu"></i> 转码</span>
                  <span class="badge" :class="badgeClass(status.transcode && status.transcode.status)">{{ statusText(status.transcode && status.transcode.status) }}</span>
                </div>
                <div class="admin-state-row">
                  <span class="admin-state-label"><i class="bi bi-badge-cc"></i> 字幕</span>
                  <span class="badge" :class="badgeClass(status.subtitles && status.subtitles.status)">{{ statusText(status.subtitles && status.subtitles.status) }}</span>
                </div>
                <div class="admin-state-row">
                  <span class="admin-state-label"><i class="bi bi-stars"></i> AI 标签</span>
                  <span class="badge" :class="badgeClass(status.aiTags && status.aiTags.status)">{{ statusText(status.aiTags && status.aiTags.status) }}</span>
                </div>
              </div>

              <div class="admin-modal-actions">
                <button class="btn btn-outline-info" type="button" :disabled="actionBusy" @click="prepareTranscode">
                  <i class="bi bi-cpu"></i>
                  <span class="ms-1">准备转码缓存</span>
                </button>
                <div class="input-group">
                  <span class="input-group-text"><i class="bi bi-translate"></i></span>
                  <select v-model="subtitleLang" class="form-select" aria-label="字幕语言">
                    <option value="auto">auto</option>
                    <option value="zh">zh</option>
                    <option value="en">en</option>
                    <option value="ja">ja</option>
                    <option value="ko">ko</option>
                  </select>
                  <button class="btn btn-outline-info" type="button" :disabled="actionBusy" @click="prepareSubtitles">字幕</button>
                </div>
                <button class="btn btn-outline-info" type="button" :disabled="actionBusy" @click="prepareAiTags">
                  <i class="bi bi-stars"></i>
                  <span class="ms-1">准备 AI 标签</span>
                </button>
                <button class="btn btn-info" type="button" @click="openWatch(selected)">
                  <i class="bi bi-play-circle"></i>
                  <span class="ms-1">打开播放页</span>
                </button>
              </div>

              <div v-if="statusLoading" class="alert alert-secondary py-2 mt-3 mb-0">
                <div class="spinner-border spinner-border-sm me-2" role="status"></div>
                状态加载中
              </div>
              <div v-if="statusMessage" class="alert alert-info py-2 mt-3 mb-0">{{ statusMessage }}</div>
            </div>
          </section>
        </div>
      </div>
    `
  };

  window.AdminPages = {
    ...(window.AdminPages || {}),
    AdminVideosPage
  };
})();
