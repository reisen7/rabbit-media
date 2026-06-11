(function () {
  const { formatSize } = MediaLibrary;

  const AdminTrashPage = {
    props: {
      requestApi: {
        type: Function,
        required: true
      }
    },
    emits: ["loading", "summary"],
    data() {
      return {
        trashItems: [],
        trashLoading: false,
        trashActionBusy: false,
        pageError: "",
        trashSearchDraft: "",
        trashSearch: "",
        trashPagination: {
          page: 1,
          limit: 50,
          total: 0,
          totalPages: 0
        },
        selectedTrashIds: []
      };
    },
    computed: {
      selectedTrashCount() {
        return this.selectedTrashIds.length;
      },
      allTrashSelected() {
        return this.trashItems.length > 0 && this.trashItems.every((item) => this.selectedTrashIds.includes(item.id));
      },
      trashResultText() {
        const page = this.trashPagination.totalPages ? `第 ${this.trashPagination.page}/${this.trashPagination.totalPages} 页` : "暂无分页";
        const search = this.trashSearch ? ` · 搜索 ${this.trashSearch}` : "";
        return `${page}${search}`;
      }
    },
    mounted() {
      this.loadTrash(1);
    },
    beforeUnmount() {
      this.$emit("loading", false);
    },
    methods: {
      formatSize,
      setLoading(value) {
        this.trashLoading = value;
        this.$emit("loading", value);
      },
      async refresh() {
        await this.loadTrash(this.trashPagination.page);
      },
      async loadTrash(page = 1) {
        this.setLoading(true);
        this.pageError = "";
        const query = new URLSearchParams({
          page: String(page),
          limit: String(this.trashPagination.limit)
        });
        if (this.trashSearch) {
          query.set("search", this.trashSearch);
        }
        try {
          const data = await this.requestApi(`/api/admin/trash?${query.toString()}`);
          this.trashItems = Array.isArray(data.items) ? data.items : [];
          this.trashPagination.page = data.page || page;
          this.trashPagination.total = data.total || 0;
          this.trashPagination.totalPages = data.totalPages || 0;
          this.selectedTrashIds = this.selectedTrashIds.filter((id) => this.trashItems.some((item) => item.id === id));
          this.$emit("summary", { trashTotal: this.trashPagination.total });
        } catch (error) {
          this.pageError = error.message || "无法获取回收站";
        } finally {
          this.setLoading(false);
        }
      },
      applyTrashSearch() {
        this.trashSearch = this.trashSearchDraft;
        this.selectedTrashIds = [];
        this.loadTrash(1);
      },
      clearTrashSearch() {
        this.trashSearchDraft = "";
        this.trashSearch = "";
        this.selectedTrashIds = [];
        this.loadTrash(1);
      },
      isTrashSelected(item) {
        return Boolean(item && this.selectedTrashIds.includes(item.id));
      },
      toggleTrashSelection(item) {
        if (!item) {
          return;
        }
        const id = item.id;
        if (this.selectedTrashIds.includes(id)) {
          this.selectedTrashIds = this.selectedTrashIds.filter((itemId) => itemId !== id);
          return;
        }
        this.selectedTrashIds = [...this.selectedTrashIds, id];
      },
      toggleTrashPageSelection() {
        const pageIds = this.trashItems.map((item) => item.id);
        if (this.allTrashSelected) {
          this.selectedTrashIds = this.selectedTrashIds.filter((id) => !pageIds.includes(id));
          return;
        }
        this.selectedTrashIds = Array.from(new Set([...this.selectedTrashIds, ...pageIds]));
      },
      async restoreTrashItem(item) {
        if (!item) {
          return;
        }
        await this.restoreTrashItems([item.id]);
      },
      async restoreSelectedTrash() {
        await this.restoreTrashItems(this.selectedTrashIds);
      },
      async restoreTrashItems(ids) {
        const targets = Array.from(new Set((ids || []).filter(Boolean)));
        if (!targets.length) {
          return;
        }
        this.trashActionBusy = true;
        this.pageError = "";
        try {
          const data = await this.requestApi("/api/admin/trash/restore", {
            method: "POST",
            body: JSON.stringify({ ids: targets })
          });
          this.selectedTrashIds = this.selectedTrashIds.filter((id) => !targets.includes(id));
          this.$emit("summary", {
            trashTotal: data.trash && typeof data.trash.total === "number" ? data.trash.total : undefined,
            index: data.index || undefined
          });
          await this.loadTrash(this.trashPagination.page);
          if (!this.trashItems.length && this.trashPagination.page > 1) {
            await this.loadTrash(Math.max(1, this.trashPagination.page - 1));
          }
          this.applyActionErrors(data, "已恢复");
        } catch (error) {
          this.pageError = error.message || "恢复失败";
        } finally {
          this.trashActionBusy = false;
        }
      },
      async deleteTrashItem(item) {
        if (!item) {
          return;
        }
        await this.deleteTrashItems([item.id]);
      },
      async deleteSelectedTrash() {
        await this.deleteTrashItems(this.selectedTrashIds);
      },
      async deleteTrashItems(ids) {
        const targets = Array.from(new Set((ids || []).filter(Boolean)));
        if (!targets.length || !window.confirm(`确定永久删除 ${targets.length} 个回收站视频？此操作不可恢复。`)) {
          return;
        }
        this.trashActionBusy = true;
        this.pageError = "";
        try {
          const data = await this.requestApi("/api/admin/trash/delete", {
            method: "POST",
            body: JSON.stringify({ ids: targets })
          });
          this.selectedTrashIds = this.selectedTrashIds.filter((id) => !targets.includes(id));
          this.$emit("summary", {
            trashTotal: data.trash && typeof data.trash.total === "number" ? data.trash.total : undefined
          });
          await this.loadTrash(this.trashPagination.page);
          if (!this.trashItems.length && this.trashPagination.page > 1) {
            await this.loadTrash(Math.max(1, this.trashPagination.page - 1));
          }
          this.applyActionErrors(data, "已永久删除");
        } catch (error) {
          this.pageError = error.message || "永久删除失败";
        } finally {
          this.trashActionBusy = false;
        }
      },
      applyActionErrors(data, successMessage) {
        const errors = Array.isArray(data && data.errors) ? data.errors : [];
        if (errors.length) {
          this.pageError = `${successMessage}，${errors.length} 个项目失败`;
        }
      }
    },
    template: `
      <div class="admin-page-stack">
        <div v-if="pageError" class="alert alert-danger">{{ pageError }}</div>

        <section class="admin-list-panel">
          <div class="admin-panel-header">
            <div>
              <h2 class="h5 mb-1">回收站</h2>
              <div class="small text-body-secondary">{{ trashResultText }}</div>
            </div>
            <form class="admin-search input-group input-group-sm" @submit.prevent="applyTrashSearch">
              <span class="input-group-text"><i class="bi bi-search"></i></span>
              <input v-model.trim="trashSearchDraft" class="form-control" type="search" placeholder="文件名或路径" aria-label="搜索回收站" />
              <button class="btn btn-outline-secondary" type="button" :disabled="!trashSearchDraft && !trashSearch" @click="clearTrashSearch" title="清空搜索">
                <i class="bi bi-x-lg"></i>
              </button>
              <button class="btn btn-outline-info" type="submit">搜索</button>
            </form>
          </div>

          <div v-if="!trashLoading && trashItems.length" class="admin-bulk-bar">
            <label class="form-check d-inline-flex align-items-center gap-2 mb-0">
              <input class="form-check-input mt-0" type="checkbox" :checked="allTrashSelected" @change="toggleTrashPageSelection" />
              <span class="small text-body-secondary">已选 {{ selectedTrashCount }}</span>
            </label>
            <div class="d-flex align-items-center gap-2">
              <button class="btn btn-outline-info btn-sm" type="button" :disabled="!selectedTrashCount || trashActionBusy" @click="restoreSelectedTrash">
                <i class="bi bi-arrow-counterclockwise"></i>
                <span class="ms-1">恢复</span>
              </button>
              <button class="btn btn-outline-danger btn-sm" type="button" :disabled="!selectedTrashCount || trashActionBusy" @click="deleteSelectedTrash">
                <i class="bi" :class="trashActionBusy ? 'bi-hourglass-split' : 'bi-trash-fill'"></i>
                <span class="ms-1">永久删除</span>
              </button>
            </div>
          </div>

          <div v-if="trashLoading" class="p-4 text-center text-body-secondary">
            <div class="spinner-border spinner-border-sm me-2" role="status"></div>
            加载中
          </div>
          <div v-else-if="trashItems.length === 0" class="empty-panel">
            <i class="bi bi-trash3"></i>
            <span>回收站为空</span>
          </div>
          <div v-else class="table-responsive admin-table-wrap">
            <table class="table table-hover align-middle admin-video-table mb-0">
              <thead>
                <tr>
                  <th class="admin-select-col">
                    <input class="form-check-input" type="checkbox" :checked="allTrashSelected" @change="toggleTrashPageSelection" aria-label="选择本页回收站项目" />
                  </th>
                  <th>文件</th>
                  <th class="d-none d-lg-table-cell">大小</th>
                  <th class="d-none d-xl-table-cell">删除时间</th>
                  <th class="text-end">操作</th>
                </tr>
              </thead>
              <tbody>
                <tr v-for="item in trashItems" :key="item.id">
                  <td class="admin-select-col">
                    <input class="form-check-input" type="checkbox" :checked="isTrashSelected(item)" @change="toggleTrashSelection(item)" aria-label="选择回收站项目" />
                  </td>
                  <td class="admin-file-cell">
                    <div class="admin-file-copy" :title="item.relativePath">
                      <span class="fw-semibold">{{ item.name }}</span>
                      <span class="small text-body-secondary">{{ item.relativePath }}</span>
                    </div>
                  </td>
                  <td class="d-none d-lg-table-cell">{{ formatSize(item.size) }}</td>
                  <td class="d-none d-xl-table-cell">{{ item.deletedAt }}</td>
                  <td>
                    <div class="d-flex justify-content-end gap-2">
                      <button class="btn btn-outline-info btn-sm icon-btn" type="button" :disabled="trashActionBusy" @click="restoreTrashItem(item)" title="恢复">
                        <i class="bi bi-arrow-counterclockwise"></i>
                      </button>
                      <button class="btn btn-outline-danger btn-sm icon-btn" type="button" :disabled="trashActionBusy" @click="deleteTrashItem(item)" title="永久删除">
                        <i class="bi bi-trash-fill"></i>
                      </button>
                    </div>
                  </td>
                </tr>
              </tbody>
            </table>
          </div>
          <div class="admin-pagination">
            <button class="btn btn-outline-secondary btn-sm icon-btn" type="button" :disabled="trashPagination.page <= 1 || trashLoading" @click="loadTrash(trashPagination.page - 1)" title="上一页">
              <i class="bi bi-chevron-left"></i>
            </button>
            <span class="small text-body-secondary text-nowrap">{{ trashPagination.page }} / {{ trashPagination.totalPages || 1 }}</span>
            <button class="btn btn-outline-secondary btn-sm icon-btn" type="button" :disabled="trashPagination.page >= trashPagination.totalPages || trashLoading" @click="loadTrash(trashPagination.page + 1)" title="下一页">
              <i class="bi bi-chevron-right"></i>
            </button>
          </div>
        </section>
      </div>
    `
  };

  window.AdminPages = {
    ...(window.AdminPages || {}),
    AdminTrashPage
  };
})();
