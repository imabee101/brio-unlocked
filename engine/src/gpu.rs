//! Vulkan compute core. Every picture buffer is allocated so other APIs (CUDA) can map the same memory.
use ash::{Device, Entry, Instance, khr, vk};
use std::ffi::CStr;

pub struct Buf {
    pub buf: vk::Buffer,
    pub mem: vk::DeviceMemory,
    pub size: u64,
    pub alloc: u64,
    pub ptr: *mut u8,
}
pub enum Kind {
    Device,
    Upload,
    Read,
}
pub struct Stage {
    pub name: &'static str,
    pub spv: &'static [u8],
    pub groups: [u32; 2],
    pub steps: u32,
}
pub struct Gpu {
    _entry: Entry,
    instance: Instance,
    pub dev: Device,
    phys: vk::PhysicalDevice,
    queue: vk::Queue,
    pool: vk::CommandPool,
    fence: vk::Fence,
    query: vk::QueryPool,
    period: f32,
    ext_fd: khr::external_memory_fd::Device,
    /// Longest wait for one frame, in ns: a graphics card that needs longer is in trouble, a processor doing its work is just slow
    patience: u64,
    pub name: String,
    pub ray_tracing: bool,
    pub bufs: Vec<Buf>,
    cmds: Vec<vk::CommandBuffer>,
    marks: Vec<String>,
}
type R<T> = Result<T, Box<dyn std::error::Error>>;

impl Gpu {
    pub fn new() -> R<Gpu> {
        unsafe {
            let entry = Entry::load()?;
            let app = vk::ApplicationInfo::default().api_version(vk::API_VERSION_1_3);
            let instance = entry.create_instance(&vk::InstanceCreateInfo::default().application_info(&app), None)?;
            let phys = instance
                .enumerate_physical_devices()?
                .into_iter()
                .max_by_key(|&d| instance.get_physical_device_properties(d).device_type == vk::PhysicalDeviceType::DISCRETE_GPU)
                .ok_or("no Vulkan device")?;
            let props = instance.get_physical_device_properties(phys);
            let name = CStr::from_ptr(props.device_name.as_ptr()).to_string_lossy().into_owned();
            let have: Vec<_> = instance.enumerate_device_extension_properties(phys)?;
            let has = |n: &CStr| have.iter().any(|e| CStr::from_ptr(e.extension_name.as_ptr()) == n);
            let ray_tracing = has(khr::acceleration_structure::NAME) && has(ash::khr::ray_query::NAME);
            let family = instance
                .get_physical_device_queue_family_properties(phys)
                .iter()
                .position(|q| q.queue_flags.contains(vk::QueueFlags::COMPUTE))
                .ok_or("no compute queue")? as u32;
            let qi = [vk::DeviceQueueCreateInfo::default().queue_family_index(family).queue_priorities(&[1.0])];
            let exts = [khr::external_memory_fd::NAME.as_ptr()];
            let mut f13 = vk::PhysicalDeviceVulkan13Features::default().synchronization2(true);
            let dev = instance.create_device(
                phys,
                &vk::DeviceCreateInfo::default().queue_create_infos(&qi).enabled_extension_names(&exts).push_next(&mut f13),
                None,
            )?;
            let queue = dev.get_device_queue(family, 0);
            let pool = dev.create_command_pool(&vk::CommandPoolCreateInfo::default().queue_family_index(family), None)?;
            let fence = dev.create_fence(&Default::default(), None)?;
            let query =
                dev.create_query_pool(&vk::QueryPoolCreateInfo::default().query_type(vk::QueryType::TIMESTAMP).query_count(128), None)?;
            let ext_fd = khr::external_memory_fd::Device::new(&instance, &dev);
            Ok(Gpu {
                _entry: entry,
                instance,
                dev,
                phys,
                queue,
                pool,
                fence,
                query,
                period: props.limits.timestamp_period,
                ext_fd,
                patience: if props.device_type == vk::PhysicalDeviceType::CPU { 120_000_000_000 } else { 1_000_000_000 },
                name,
                ray_tracing,
                bufs: vec![],
                cmds: vec![],
                marks: vec![],
            })
        }
    }
    pub fn add(&mut self, size: u64, kind: Kind) -> R<usize> {
        use vk::MemoryPropertyFlags as F;
        unsafe {
            let share = matches!(kind, Kind::Device);
            let fd = vk::ExternalMemoryHandleTypeFlags::OPAQUE_FD;
            let mut ext = vk::ExternalMemoryBufferCreateInfo::default().handle_types(fd);
            let mut ci = vk::BufferCreateInfo::default()
                .size(size)
                .usage(vk::BufferUsageFlags::STORAGE_BUFFER | vk::BufferUsageFlags::TRANSFER_SRC | vk::BufferUsageFlags::TRANSFER_DST);
            if share {
                ci = ci.push_next(&mut ext);
            }
            let buf = self.dev.create_buffer(&ci, None)?;
            let req = self.dev.get_buffer_memory_requirements(buf);
            let want = match kind {
                Kind::Device => F::DEVICE_LOCAL,
                Kind::Upload => F::HOST_VISIBLE | F::HOST_COHERENT,
                Kind::Read => F::HOST_VISIBLE | F::HOST_COHERENT | F::HOST_CACHED,
            };
            let mp = self.instance.get_physical_device_memory_properties(self.phys);
            let ty = (0..mp.memory_type_count)
                .find(|&i| req.memory_type_bits >> i & 1 == 1 && mp.memory_types[i as usize].property_flags.contains(want))
                .ok_or("no fitting memory type")?;
            let mut ded = vk::MemoryDedicatedAllocateInfo::default().buffer(buf);
            let mut exp = vk::ExportMemoryAllocateInfo::default().handle_types(fd);
            let mut ai = vk::MemoryAllocateInfo::default().allocation_size(req.size).memory_type_index(ty);
            if share {
                ai = ai.push_next(&mut ded).push_next(&mut exp);
            }
            let mem = self.dev.allocate_memory(&ai, None)?;
            self.dev.bind_buffer_memory(buf, mem, 0)?;
            let ptr =
                if share { std::ptr::null_mut() } else { self.dev.map_memory(mem, 0, vk::WHOLE_SIZE, Default::default())? as *mut u8 };
            if !ptr.is_null() {
                std::ptr::write_bytes(ptr, 0, size as usize);
            }
            self.bufs.push(Buf { buf, mem, size, alloc: req.size, ptr });
            Ok(self.bufs.len() - 1)
        }
    }
    /// File descriptor of a device buffer's memory, for CUDA or another process.
    pub fn export(&self, i: usize) -> R<i32> {
        Ok(unsafe {
            self.ext_fd.get_memory_fd(
                &vk::MemoryGetFdInfoKHR::default().memory(self.bufs[i].mem).handle_type(vk::ExternalMemoryHandleTypeFlags::OPAQUE_FD),
            )?
        })
    }
    /// Record one command buffer per binding table; `copies` run first, then every stage in order.
    pub fn record(&mut self, stages: &[Stage], tables: &[Vec<usize>], copies: &[(usize, usize)]) -> R<()> {
        unsafe {
            let d = &self.dev;
            let n = tables[0].len() as u32;
            let binds: Vec<_> = (0..n)
                .map(|i| {
                    vk::DescriptorSetLayoutBinding::default()
                        .binding(i)
                        .descriptor_type(vk::DescriptorType::STORAGE_BUFFER)
                        .descriptor_count(1)
                        .stage_flags(vk::ShaderStageFlags::COMPUTE)
                })
                .collect();
            let sl = [d.create_descriptor_set_layout(&vk::DescriptorSetLayoutCreateInfo::default().bindings(&binds), None)?];
            let pr = [vk::PushConstantRange::default().stage_flags(vk::ShaderStageFlags::COMPUTE).size(4)];
            let layout =
                d.create_pipeline_layout(&vk::PipelineLayoutCreateInfo::default().set_layouts(&sl).push_constant_ranges(&pr), None)?;
            let mut pipes = vec![];
            for s in stages {
                let code = ash::util::read_spv(&mut std::io::Cursor::new(s.spv))?;
                let m = d.create_shader_module(&vk::ShaderModuleCreateInfo::default().code(&code), None)?;
                let ci = [vk::ComputePipelineCreateInfo::default()
                    .layout(layout)
                    .stage(vk::PipelineShaderStageCreateInfo::default().stage(vk::ShaderStageFlags::COMPUTE).module(m).name(c"main"))];
                pipes.push(d.create_compute_pipelines(vk::PipelineCache::null(), &ci, None).map_err(|e| e.1)?[0]);
                d.destroy_shader_module(m, None);
            }
            let ps = [vk::DescriptorPoolSize { ty: vk::DescriptorType::STORAGE_BUFFER, descriptor_count: n * tables.len() as u32 }];
            let dp =
                d.create_descriptor_pool(&vk::DescriptorPoolCreateInfo::default().max_sets(tables.len() as u32).pool_sizes(&ps), None)?;
            self.cmds = d.allocate_command_buffers(
                &vk::CommandBufferAllocateInfo::default().command_pool(self.pool).command_buffer_count(tables.len() as u32),
            )?;
            for (t, &cb) in tables.iter().zip(&self.cmds) {
                let set = d.allocate_descriptor_sets(&vk::DescriptorSetAllocateInfo::default().descriptor_pool(dp).set_layouts(&sl))?;
                let info: Vec<_> =
                    t.iter().map(|&b| [vk::DescriptorBufferInfo { buffer: self.bufs[b].buf, offset: 0, range: vk::WHOLE_SIZE }]).collect();
                let w: Vec<_> = info
                    .iter()
                    .enumerate()
                    .map(|(i, b)| {
                        vk::WriteDescriptorSet::default()
                            .dst_set(set[0])
                            .dst_binding(i as u32)
                            .descriptor_type(vk::DescriptorType::STORAGE_BUFFER)
                            .buffer_info(b)
                    })
                    .collect();
                d.update_descriptor_sets(&w, &[]);
                d.begin_command_buffer(cb, &Default::default())?;
                d.cmd_reset_query_pool(cb, self.query, 0, 128);
                d.cmd_write_timestamp2(cb, vk::PipelineStageFlags2::ALL_COMMANDS, self.query, 0);
                self.marks.clear();
                let all = vk::PipelineStageFlags2::ALL_COMMANDS;
                let rw = vk::AccessFlags2::MEMORY_READ | vk::AccessFlags2::MEMORY_WRITE;
                let bar = [vk::MemoryBarrier2::default()
                    .src_stage_mask(all)
                    .src_access_mask(vk::AccessFlags2::MEMORY_WRITE)
                    .dst_stage_mask(all | vk::PipelineStageFlags2::HOST)
                    .dst_access_mask(rw | vk::AccessFlags2::HOST_READ)];
                let dep = vk::DependencyInfo::default().memory_barriers(&bar);
                let mut mark = |name: String| {
                    d.cmd_pipeline_barrier2(cb, &dep);
                    self.marks.push(name);
                    d.cmd_write_timestamp2(cb, all, self.query, self.marks.len() as u32);
                };
                for &(a, b) in copies {
                    d.cmd_copy_buffer(
                        cb,
                        self.bufs[a].buf,
                        self.bufs[b].buf,
                        &[vk::BufferCopy::default().size(self.bufs[a].size.min(self.bufs[b].size))],
                    );
                }
                mark("upload".into());
                d.cmd_bind_descriptor_sets(cb, vk::PipelineBindPoint::COMPUTE, layout, 0, &set, &[]);
                for (s, &p) in stages.iter().zip(&pipes) {
                    d.cmd_bind_pipeline(cb, vk::PipelineBindPoint::COMPUTE, p);
                    for k in 0..s.steps {
                        d.cmd_push_constants(cb, layout, vk::ShaderStageFlags::COMPUTE, 0, &k.to_ne_bytes());
                        d.cmd_dispatch(cb, s.groups[0], s.groups[1], 1);
                        mark(s.name.into());
                    }
                }
                d.end_command_buffer(cb)?;
            }
            Ok(())
        }
    }
    /// One-off copy into fast memory.
    pub fn fill(&mut self, to: usize, data: &[u8]) -> R<()> {
        let tmp = self.add(data.len() as u64, Kind::Upload)?;
        unsafe {
            std::ptr::copy_nonoverlapping(data.as_ptr(), self.bufs[tmp].ptr, data.len());
            let cb = self
                .dev
                .allocate_command_buffers(&vk::CommandBufferAllocateInfo::default().command_pool(self.pool).command_buffer_count(1))?;
            self.dev.begin_command_buffer(cb[0], &Default::default())?;
            self.dev.cmd_copy_buffer(cb[0], self.bufs[tmp].buf, self.bufs[to].buf, &[vk::BufferCopy::default().size(data.len() as u64)]);
            self.dev.end_command_buffer(cb[0])?;
            self.dev.queue_submit(self.queue, &[vk::SubmitInfo::default().command_buffers(&cb)], vk::Fence::null())?;
            self.dev.queue_wait_idle(self.queue)?;
            let b = self.bufs.pop().unwrap();
            self.dev.destroy_buffer(b.buf, None);
            self.dev.free_memory(b.mem, None);
        }
        Ok(())
    }
    pub fn run(&self, which: usize) -> R<()> {
        unsafe {
            let cb = [vk::CommandBufferSubmitInfo::default().command_buffer(self.cmds[which])];
            self.dev.reset_fences(&[self.fence])?;
            self.dev.queue_submit2(self.queue, &[vk::SubmitInfo2::default().command_buffer_infos(&cb)], self.fence)?;
            self.dev.wait_for_fences(&[self.fence], true, self.patience)?;
            Ok(())
        }
    }
    /// Milliseconds per stage of the last run.
    pub fn times(&self) -> Vec<(String, f32)> {
        let mut t = vec![0u64; self.marks.len() + 1];
        if unsafe { self.dev.get_query_pool_results(self.query, 0, &mut t, vk::QueryResultFlags::TYPE_64) }.is_err() {
            return vec![];
        }
        let mut o: Vec<(String, f32)> = vec![];
        for (i, m) in self.marks.iter().enumerate() {
            let ms = (t[i + 1] - t[i]) as f32 * self.period / 1e6;
            match o.last_mut() {
                Some(l) if l.0 == *m => l.1 += ms,
                _ => o.push((m.clone(), ms)),
            }
        }
        o
    }
}
