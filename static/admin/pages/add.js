(function () {
  const { formatSize } = MediaLibrary;

  const IMPORT_MODES = [
    { key: "upload", label: "文件上传", icon: "bi-upload" },
    { key: "magnet", label: "磁力下载", icon: "bi-magnet" },
    { key: "parse", label: "页面解析", icon: "bi-globe2" }
  ];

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
        pageUrl: "",
        parsedCandidates: [],
        selectedCandidateUrl: "",
        jobs: []
      };
    },
    mounted() {
      this.loadJobs();
    },
    beforeUnmount() {
      this.$emit("loading", false);
    },
    methods: {
      formatSize,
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
        const files = event.target.files;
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
        const query = new URLSearchParams({
          filename: this.uploadFile.name,
          targetDir: this.targetDir || "imports"
        });
        try {
          const data = await this.requestApi(`/api/admin/import/upload?${query.toString()}`, {
            method: "POST",
            headers: { "Content-Type": "application/octet-stream" },
            body: this.uploadFile
          });
          this.message = `已上传：${data.item && data.item.relativePath ? data.item.relativePath : this.uploadFile.name}`;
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
      async submitMagnet() {
        if (!this.magnet.trim()) {
          this.pageError = "请输入磁力链接";
          return;
        }
        await this.submitImport("/api/admin/import/magnet", {
          magnet: this.magnet.trim(),
          targetDir: this.targetDir || "imports"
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
          const data = await this.requestApi("/api/admin/import/page/parse", {
            method: "POST",
            body: JSON.stringify({ url: this.pageUrl.trim() })
          });
          this.parsedCandidates = Array.isArray(data.candidates) ? data.candidates : [];
          if (this.parsedCandidates.length) {
            this.selectedCandidateUrl = this.parsedCandidates[0].url;
          }
          this.message = this.parsedCandidates.length ? `找到 ${this.parsedCandidates.length} 个候选` : "没有找到可导入的视频或磁力链接";
        } catch (error) {
          this.pageError = error.message || "页面解析失败";
        } finally {
          this.setLoading(false);
        }
      },
      async importCandidate(candidate) {
        const item = candidate || this.parsedCandidates.find((value) => value.url === this.selectedCandidateUrl);
        if (!item) {
          this.pageError = "请选择一个候选";
          return;
        }
        if (item.type === "magnet") {
          await this.submitImport("/api/admin/import/magnet", {
            magnet: item.url,
            targetDir: this.targetDir || "imports"
          }, "磁力下载任务已提交");
          return;
        }
        await this.submitImport("/api/admin/import/url", {
          url: item.url,
          targetDir: this.targetDir || "imports"
        }, "URL 下载任务已提交");
      },
      async submitImport(url, payload, successMessage) {
        this.setLoading(true);
        this.pageError = "";
        this.message = "";
        try {
          const data = await this.requestApi(url, {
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
      async loadJobs(quiet = false) {
        if (!quiet) {
          this.setLoading(true);
          this.pageError = "";
        }
        try {
          const data = await this.requestApi("/api/admin/import/jobs");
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
      jobBadgeClass(status) {
        if (status === "completed") {
          return "text-bg-success";
        }
        if (status === "running" || status === "queued") {
          return "text-bg-info";
        }
        if (status === "failed") {
          return "text-bg-danger";
        }
        return "text-bg-secondary";
      },
      candidateIcon(type) {
        return type === "magnet" ? "bi-magnet" : "bi-link-45deg";
      }
    },
    template: `
      <div class="admin-page-stack">
        <div v-if="pageError" class="alert alert-danger">{{ pageError }}</div>
        <div v-if="message" class="alert alert-info">{{ message }}</div>

        <section class="admin-list-panel">
          <div class="admin-panel-header">
            <div>
              <h2 class="h5 mb-1">视频添加</h2>
              <div class="small text-body-secondary">上传、本机下载任务和页面候选解析</div>
            </div>
            <div class="admin-mode-switch" role="tablist" aria-label="添加方式">
              <button
                v-for="mode in modes"
                :key="mode.key"
                class="btn btn-sm"
                :class="activeMode === mode.key ? 'btn-info' : 'btn-outline-secondary'"
                type="button"
                @click="switchMode(mode.key)"
              >
                <i class="bi" :class="mode.icon"></i>
                <span class="ms-1">{{ mode.label }}</span>
              </button>
            </div>
          </div>

          <div class="admin-import-body">
            <div class="admin-import-target">
              <label class="form-label" for="admin-import-target">保存目录</label>
              <div class="input-group">
                <span class="input-group-text"><i class="bi bi-folder2-open"></i></span>
                <input id="admin-import-target" v-model.trim="targetDir" class="form-control" placeholder="imports" />
              </div>
            </div>

            <div v-if="activeMode === 'upload'" class="admin-import-pane">
              <label class="form-label" for="admin-upload-file">选择视频文件</label>
              <input id="admin-upload-file" class="form-control" type="file" accept="video/*,.mkv,.ts,.m2ts" @change="onFileChange" />
              <div v-if="uploadFile" class="admin-state-row mt-3">
                <span class="admin-state-label"><i class="bi bi-file-earmark-play"></i> {{ uploadFile.name }}</span>
                <span class="badge text-bg-secondary">{{ formatSize(uploadFile.size) }}</span>
              </div>
              <button class="btn btn-info mt-3" type="button" :disabled="loading || !uploadFile" @click="uploadSelectedFile">
                <i class="bi" :class="loading ? 'bi-hourglass-split' : 'bi-upload'"></i>
                <span class="ms-1">{{ loading && uploadProgressName ? "上传中" : "上传" }}</span>
              </button>
            </div>

            <div v-else-if="activeMode === 'magnet'" class="admin-import-pane">
              <label class="form-label" for="admin-magnet">磁力链接</label>
              <textarea id="admin-magnet" v-model.trim="magnet" class="form-control" rows="4" placeholder="magnet:?xt=urn:btih:..."></textarea>
              <button class="btn btn-info mt-3" type="button" :disabled="loading || !magnet" @click="submitMagnet">
                <i class="bi" :class="loading ? 'bi-hourglass-split' : 'bi-magnet'"></i>
                <span class="ms-1">提交下载</span>
              </button>
            </div>

            <div v-else class="admin-import-pane">
              <label class="form-label" for="admin-page-url">页面地址</label>
              <div class="input-group">
                <span class="input-group-text"><i class="bi bi-globe2"></i></span>
                <input id="admin-page-url" v-model.trim="pageUrl" class="form-control" type="url" placeholder="https://example.com/page" />
                <button class="btn btn-outline-info" type="button" :disabled="loading || !pageUrl" @click="parsePage">解析</button>
              </div>
              <div v-if="parsedCandidates.length" class="admin-candidate-list mt-3">
                <div v-for="candidate in parsedCandidates" :key="candidate.url" class="admin-candidate-row">
                  <div class="min-w-0">
                    <div class="admin-state-label">
                      <i class="bi" :class="candidateIcon(candidate.type)"></i>
                      <span class="text-uppercase small">{{ candidate.type }}</span>
                      <span class="fw-semibold text-truncate">{{ candidate.name }}</span>
                    </div>
                    <div class="small text-body-secondary text-truncate">{{ candidate.url }}</div>
                  </div>
                  <button class="btn btn-outline-info btn-sm" type="button" :disabled="loading" @click="importCandidate(candidate)">
                    <i class="bi bi-download"></i>
                    <span class="ms-1">导入</span>
                  </button>
                </div>
              </div>
            </div>
          </div>
        </section>

        <section class="admin-list-panel">
          <div class="admin-panel-header">
            <div>
              <h2 class="h5 mb-1">导入任务</h2>
              <div class="small text-body-secondary">最近提交的下载任务</div>
            </div>
            <button class="btn btn-outline-info btn-sm" type="button" :disabled="loading" @click="loadJobs">
              <i class="bi bi-arrow-clockwise"></i>
              <span class="ms-1">刷新</span>
            </button>
          </div>
          <div v-if="jobs.length === 0" class="empty-panel">
            <i class="bi bi-inbox"></i>
            <span>暂无导入任务</span>
          </div>
          <div v-else class="admin-job-grid">
            <div v-for="job in jobs" :key="job.id" class="admin-state-row">
              <span class="admin-state-label min-w-0">
                <i class="bi" :class="job.type === 'magnet' ? 'bi-magnet' : 'bi-link-45deg'"></i>
                <span class="text-truncate">{{ job.filename || job.source || job.id }}</span>
              </span>
              <span class="badge" :class="jobBadgeClass(job.status)">{{ job.status }}</span>
            </div>
          </div>
        </section>
      </div>
    `
  };

  window.AdminPages = {
    ...(window.AdminPages || {}),
    AdminAddPage
  };
})();
