from pathlib import Path
import os
from datetime import datetime,date,time,timedelta
from dataclasses import replace
from copy import deepcopy
from functools import partial
import streamlit as st
from schedule_input.ui.i18n import tr,language,weekday_labels
from streamlit_calendar import calendar
from schedule_input.domain.models import *
from schedule_input.domain.validation import *
from schedule_input.application.mapper import TaskFactory,hh,DefaultsProvider
from schedule_input.application.parsers import DateTimeParser
from schedule_input.application.services import TaskInputService
from schedule_input.application.preview import PreviewService
from schedule_input.application.import_export import ImportExportService
from schedule_input.infrastructure.repositories import JsonFileRepository
from schedule_input.infrastructure.io import SampleDataProvider,CsvXlsxGateway,FIELDS

st.set_page_config(page_title=tr('Quản lý lịch tuần',st.query_params.get('lang','vi')),page_icon='📅',layout='wide')
if st.session_state.get('app_version') != 4 or ('service' in st.session_state and type(st.session_state.service.data) is not ScheduleInput):
    signed_in=st.session_state.get('auth_user')
    st.session_state.clear()
    st.session_state.app_version=4
    if signed_in:st.session_state.auth_user=signed_in

# --- Đăng ký / đăng nhập / phân quyền -------------------------------------
try:
    from user_portal.auth import init_portal
except ModuleNotFoundError:  # chưa chạy lại `pip install -e .` sau khi thêm user_portal
    import sys
    sys.path.insert(0,str(Path(__file__).resolve().parents[2]/'src'))
    from user_portal.auth import init_portal
from user_portal.paths import user_data_dir,user_history_path
from user_portal.ui_auth import render_auth_page,logout
from user_portal.ui_admin import render_admin_page
from user_portal.ui_rating import render_finalize_and_rating
from schedule_input.ui.theme import apply_theme

@st.cache_resource
def portal_ready():
    init_portal();return True
portal_ready()
st.session_state.setdefault('ui_theme',st.query_params.get('theme','light') if st.query_params.get('theme','light') in ('light','dark') else 'light')
st.session_state.setdefault('ui_language',st.query_params.get('lang','vi') if st.query_params.get('lang','vi') in ('vi','en') else 'vi')
current_user=st.session_state.get('auth_user')
if current_user is None:
    apply_theme(st.session_state.ui_theme);render_auth_page();st.stop()
if current_user.is_admin:
    apply_theme(st.session_state.ui_theme);render_admin_page(current_user);st.stop()


def draft_repository():
    # Mỗi người dùng có thư mục dữ liệu riêng, nên nháp của người này không lẫn sang người khác.
    return JsonFileRepository(user_data_dir(current_user.id) / 'schedule_input_draft.json')


if 'service' not in st.session_state:
    now=datetime.combine(date.today()-timedelta(days=date.today().weekday()),time.min); default=ScheduleInput(PlanningWindow(now.date(),now))
    repo=draft_repository()
    data,override,notes=repo.load(default)
    st.session_state.service=TaskInputService(data,repo,override)
    st.session_state.notes=notes;st.session_state.page='input';st.session_state.rev=0
    st.session_state.old_week=data.window.week_start<default.window.week_start
st.session_state.history_path=user_history_path(current_user.id)
from schedule_input.ui.theme import banner,status_badges
from schedule_input.ui.task_table import render_table
from schedule_input.ui.preferences import load_colors,save_colors,color_picker
from schedule_input.application.calendar_edit import moved_task
mode=st.session_state.ui_theme
apply_theme(mode)
s=st.session_state.service
preferences_path=s.repository.path.with_name('calendar_colors.json')
if 'task_colors' not in st.session_state:st.session_state.task_colors=load_colors(preferences_path)
s.now_override=datetime.combine(s.data.window.week_start,time.min)
s.data.window=replace(s.data.window,now=datetime.combine(s.data.window.week_start,time.min))

def refresh():
    st.session_state.pop('snapshot',None)
    st.session_state.pop('edit_request',None)
    st.session_state.pop('table_error_True',None)
    st.session_state.pop('table_error_False',None)
    st.session_state.rev+=1;st.rerun()
def report_ui(report):
    for i in report.issues:
        label={'Error':st.error,'Warning':st.warning,'Info':st.info}[i.severity.value]
        task=s.data._tasks.get(i.task_id)
        label((task.name+' · ' if task else '')+tr(i.message))
def save_settings(window,override):
    candidate=deepcopy(s.data);candidate.window=window
    s.repository.save(candidate,override);s.history.append(s.data);s.data=candidate;s.now_override=override
def field_error(report,name):
    for issue in report.by_field(name):
        if issue.severity==Severity.ERROR:st.error(tr(issue.message))

@st.dialog(tr('Sửa công việc'),width='large')
def editor(fixed,id=None):
    raw=s.get_for_edit(id) if id else {}
    key=f'form_{id}_{st.session_state.rev}'
    row={}
    if raw.get('id'):row['id']=raw['id']
    row['name']=st.text_input(tr('Tên công việc'),raw.get('name',''),max_chars=100,key=key+'name')
    if fixed:
        labels=dict(zip([d.value for d in Weekday],weekday_labels()))
        days=st.pills(tr('Lặp hằng tuần'),list(labels),selection_mode='multi',default=raw.get('repeat','').split(',') if raw.get('repeat') else [],format_func=lambda x:labels[x],key=key+'days')
        row['repeat']=','.join(days)
        if not days:row['one_off_date']=st.date_input(tr('Ngày diễn ra'),value=DateTimeParser.day(raw['one_off_date']) if raw.get('one_off_date') else s.data.window.week_start,format='DD/MM/YYYY',key=key+'day').isoformat()
        a,b=st.columns(2)
        row['start']=a.text_input(tr('Giờ bắt đầu (HH:mm)'),raw.get('start',''),key=key+'start')
        row['end']=b.text_input(tr('Giờ kết thúc (cho phép 24:00)'),raw.get('end',''),key=key+'end')
        row['prep_min']=st.slider('Thời gian chuẩn bị (phút)' if language()=='vi' else 'Preparation time (minutes)',0,90,int(raw.get('prep_min') or 0),key=key+'prep')
        row['after_min']=st.slider('Thời gian dự trù sau công việc (phút)' if language()=='vi' else 'Time reserved after task (minutes)',0,60,int(raw.get('after_min') or 0),key=key+'after')
        row['removable_when_busy']=st.toggle(tr('Có thể xóa khi bận'),value=raw.get('removable_when_busy')=='Có',key=key+'removable',help=tr('Khi một việc có hạn bị xung đột, hệ thống được phép đề xuất xóa lần diễn ra này (vào ngày hạn chót và các ngày trước đó) để lấy chỗ.'))
        try:
            duration=TimeRange(DateTimeParser.time(row['start']),DateTimeParser.time(row['end'],True)).duration_min();st.caption(tr(f'Thời lượng: {duration} phút'))
        except ValueError:pass
    else:
        row['mandatory']=st.toggle(tr('Bắt buộc'),value=raw.get('mandatory','Có')=='Có',key=key+'mandatory')
        row['importance']=st.select_slider(tr('Mức quan trọng'),options=[1,2,3],value=int(raw.get('importance') or 2),key=key+'importance')
        deadline=DateTimeParser.parse(raw['deadline']) if raw.get('deadline') else None
        free_end=datetime.combine(s.data.window.week_end(),time(23,59))
        free_deadline=st.checkbox('Không có hạn chót cụ thể' if language()=='vi' else 'Free deadline',value=deadline==free_end,key=key+'free_deadline')
        if free_deadline:
            row['deadline']=free_end.isoformat(timespec='minutes')
        else:
            a,b=st.columns(2)
            day=a.date_input(tr('Ngày hạn chót'),deadline.date() if deadline else None,format='DD/MM/YYYY',key=key+'deadline_day')
            clock=b.time_input(tr('Giờ hạn chót'),deadline.time() if deadline else time(23,59),step=60,key=key+'deadline_time')
            row['deadline']=datetime.combine(day,clock).isoformat(timespec='minutes') if day else ''
        row['remaining_min']=st.text_input(tr('Thời lượng (phút, ví dụ 60 hoặc 1h30)'),raw.get('remaining_min',''),key=key+'remaining')
        row['focus']=st.radio(tr('Mức tập trung'),['high','low'],index=0 if raw.get('focus','high')=='high' else 1,horizontal=True,key=key+'focus')
        row['buffer_min']=st.slider(tr('Nghỉ ngơi sau công việc'),0,60,int(raw.get('buffer_min') or 15),step=5,key=key+'buffer')
        with st.expander(tr('Tùy chọn nâng cao'),expanded=bool(raw)):
            row['earliest_start']=st.text_input(tr('Bắt đầu sớm nhất (dd/mm/yyyy HH:mm, có thể để trống)'),raw.get('earliest_start',''),key=key+'earliest')
            mn,mx=DefaultsProvider.chunk(row['focus']);a,b=st.columns(2)
            row['chunk_min']=a.number_input(tr('Chunk min'),1,value=int(raw.get('chunk_min') or mn),key=key+'mn'+row['focus'])
            row['chunk_max']=b.number_input(tr('Chunk max'),1,value=int(raw.get('chunk_max') or mx),key=key+'mx'+row['focus'])
    chosen_color=None
    if id and st.session_state.page=='preview':
        chosen_color=color_picker('task_color_'+key,st.session_state.task_colors.get(id),language())
    buttons=st.columns([1,1,2,1])
    if buttons[0].button(tr('Lưu'),type='primary',key=key+'save'):
        report=s.submit(row,fixed)
        if report.has_errors():report_ui(report)
        else:
            if id and st.session_state.page=='preview':
                if chosen_color:st.session_state.task_colors[id]=chosen_color
                else:st.session_state.task_colors.pop(id,None)
                save_colors(preferences_path,st.session_state.task_colors)
            refresh()
    if id and buttons[3].button(tr('Xóa việc này'),key=key+'delete'):s.remove(id);refresh()
    if buttons[1].button(tr('Hủy'),key=key+'cancel'):refresh()

@st.dialog(tr('Thông tin công việc'),width='small')
def scheduled_task_details(block,week_start,deadline_task=None,fixed_task=None):
    from html import escape

    monday=datetime.combine(week_start,time.min)
    start=monday+timedelta(minutes=block.start)
    end=monday+timedelta(minutes=block.end)
    ends_at=f'{end:%H:%M}' if start.date()==end.date() else f'{end:%d/%m/%Y %H:%M}'
    kinds={'deadline':'Việc có hạn chót','fixed':'Việc cố định',
           'reserve':'Chuẩn bị / di chuyển' if block.ref_id else 'Nghỉ ngơi'}
    fields=[
        ('Loại',tr(kinds[block.kind])),
        ('Giờ đã xếp',f'{start:%d/%m/%Y %H:%M} – {ends_at}'),
        ('Thời lượng khối',tr(f'{block.end-block.start} phút')),
    ]
    if deadline_task is not None:
        deadline=monday+timedelta(minutes=deadline_task.deadline)
        fields.extend([
            ('Hạn chót',f'{deadline:%d/%m/%Y %H:%M}'),
            ('Mức quan trọng',f'{deadline_task.importance}/3'),
            ('Bắt buộc',tr('Có' if deadline_task.mandatory else 'Không')),
            ('Tổng thời lượng',tr(f'{deadline_task.remaining_min} phút')),
        ])
    if fixed_task is not None:
        fields.extend([
            ('Thời gian chuẩn bị',tr(f'{fixed_task.prep_min} phút')),
            ('Thời gian dự trù',tr(f'{fixed_task.after_min} phút')),
        ])
    st.html(f'<h3>{escape(block.title)}</h3>')
    st.markdown('\n'.join(f'- **{tr(label)}** · {value}' for label,value in fields))


@st.fragment
def preview_panel():
    from schedule_input.ui.calendar_view import render_calendar
    preview_data=deepcopy(s.data)
    preview_data.window=replace(preview_data.window,now=datetime.now())
    if st.session_state.get('preview_current_week',False):
        today=preview_data.window.now.date()
        preview_data.window=replace(preview_data.window,week_start=today-timedelta(days=today.weekday()))
    model=PreviewService().build(preview_data);report=s.review()
    lang=language()
    snapshot=st.session_state.get('snapshot')
    fullscreen=st.session_state.get('calendar_fullscreen',False)
    main,side=st.columns([4,1.25],gap='large')
    planned_events=None
    planned_blocks={}
    fixed_swatch=''
    if snapshot and preview_data.window.week_start==s.data.window.week_start:
        from conflict_resolver.calendar_view import BLOCK_COLORS, calendar_events, deadline_styles, schedule_blocks
        from conflict_resolver.schedule_view import build_full_schedule
        from conflict_resolver.ui import render as render_planning
        from schedule_preparation.ui_adapter import snapshot_to_raw

        controls=main.container()
        _,meta=snapshot_to_raw(snapshot)
        fixed_colors={ref:st.session_state.task_colors[task_id] for ref,task_id in meta.fixed_ui_ids.items()
                      if task_id in st.session_state.task_colors}
        styles=deadline_styles(snapshot.to_dict()['deadline_tasks'])
        plan=render_planning(snapshot,controls,fixed_colors,styles,lang)
        if plan is not None:
            context,result=plan
            entries=build_full_schedule(context,result.chunks)
            blocks=schedule_blocks(entries,context.active_windows,lang)
            planned_events=calendar_events(preview_data.window.week_start,blocks,styles,fixed_colors)
            click_revision=st.session_state.get('planned_click_revision',0)
            for event,block in zip(planned_events,blocks):
                if block.kind!='sleep':
                    event['interactive']=True
                    event['extendedProps']={'click_revision':click_revision}
                    planned_blocks[event['id']]=block
            fixed_swatch=f' style="background:{BLOCK_COLORS["fixed"][0]}"'
    with main:
        with st.container(border=True,key='calendar_card'):
            state='true' if fullscreen else 'false'
            st.html(f'<span class="calendar-view-mode" data-expanded="{state}" hidden></span>')
            heading,zoom=st.columns([4,1.5],vertical_alignment='center')
            heading.subheader(tr(f'{preview_data.window.week_start:%d/%m} – {preview_data.window.week_end():%d/%m/%Y}'))
            def toggle_calendar_size():
                st.session_state.calendar_fullscreen=not st.session_state.get('calendar_fullscreen',False)
            zoom.button(tr('Thu nhỏ' if fullscreen else 'Phóng to'),key='zoom_calendar',
                        icon=':material/fullscreen_exit:' if fullscreen else ':material/fullscreen:',
                        on_click=toggle_calendar_size,width='stretch')
            if not fullscreen and st.session_state.get('preview_current_week',False):
                st.caption(tr('Đang xem tuần hiện tại. Tuần lập lịch và dữ liệu đã lưu được giữ nguyên.'))
                if st.button(tr('← Quay lại tuần đang lập lịch'),key='planning_week'):
                    st.session_state.preview_current_week=False
                    st.rerun(scope='app')
            if not fullscreen and not preview_data.window.contains(preview_data.window.now):
                st.info(tr('Vạch đỏ chỉ hiện trong tuần có ngày hôm nay. Tuần đang xem không chứa ngày hiện tại.'))
                if st.button(tr('Xem tuần hiện tại'),key='current_week'):
                    st.session_state.preview_current_week=True
                    st.rerun(scope='app')
            calendar_key=f'calendar_preview_{preview_data.window.week_start}_{mode}_{language()}'
            def calendar_changed():
                value=st.session_state.get(calendar_key) or {}
                if planned_events is not None:
                    event=value.get('eventClick',{}).get('event',{})
                    if (value.get('callback')=='eventClick' and event.get('id') in planned_blocks
                            and event.get('extendedProps',{}).get('click_revision')==click_revision):
                        st.session_state.planned_click=event['id']
                        # The component sends identical payloads for repeat clicks unless the revision changes.
                        st.session_state.planned_click_revision=click_revision+1
                    return
                from schedule_input.application.calendar_callback import handle_calendar_event
                handle_calendar_event(s,st.session_state,value)
            render_calendar(preview_data,model,report,st.session_state.rev,mode,language(),st.session_state.task_colors,
                            component_key=calendar_key,on_change=calendar_changed,
                            sync_revision=st.session_state.get('calendar_sync',0),planned_events=planned_events,
                            fullscreen=fullscreen)
            if st.session_state.get('calendar_error'):report_ui(st.session_state.calendar_error)
            if st.session_state.get('calendar_message'):st.error(st.session_state.pop('calendar_message'))
            if planned_events is None and not fullscreen:
                st.caption('Kéo để dời giờ theo bước 10 phút. Với việc lặp, thay đổi áp dụng cho toàn bộ lịch lặp.' if lang=='vi' else 'Drag in 10-minute steps. Moving a recurring task updates the entire series.')
    with side:
        with st.container(border=True,key="summary_card"):
            st.subheader(tr('Tóm tắt'))
            if planned_events is None:
                st.markdown(tr(f'**{len(s.data.fixed_tasks)} việc cố định**'))
                st.caption(tr(f'{len(model.events)} khối · {len(model.bands)} dải ngủ mặc định'))
            else:
                count=len(result.chunks)
                st.markdown(f'**{count} khối deadline đã xếp**' if lang=='vi' else f'**{count} scheduled deadline blocks**')
            status_badges(report)
        with st.container(border=True,key="legend_card"):
            st.subheader(tr('Chú giải'))
            sleep_label=tr('Giờ ngủ')
            if planned_events is None:
                sleep_label+=f' {hh(s.data.window.sleep.start)}–{hh(s.data.window.sleep.end)}'
            st.html(f'<div class="legend"><span class="swatch"{fixed_swatch}></span>'+tr('Việc cố định (tên + giờ)')+'</div><div class="legend"><span class="swatch sleep"></span>'+sleep_label+'</div><div class="legend"><span class="swatch line"></span>'+tr('Thời gian hiện tại')+'</div>')
            if planned_events is None:
                st.caption(tr('Bấm vào một việc để sửa nhanh. Việc có deadline chưa được xếp nên chưa hiện ở đây.'))
            else:
                st.caption('Mức quan trọng · ① nhạt · ② vừa · ③ đậm' if lang=='vi'
                           else 'Importance · ① light · ② medium · ③ dark')
                st.caption(tr('Bấm vào một khối để xem thông tin công việc.'))
        if st.button(tr('← Quay lại nhập'),use_container_width=True):st.session_state.page='input';refresh()
        if not snapshot and st.button(
            tr("Đúng rồi, tiếp tục"),
            key="confirm_snapshot",
            type="primary",
            disabled=report.has_errors(),
            use_container_width=True,
        ):
            try:
                st.session_state.snapshot = s.confirm()
            except ValueError as ex:
                st.error(tr(str(ex)))
            else:
                st.rerun(scope="app")
        if snapshot:st.download_button(tr('Xuất snapshot JSON để debug'),snapshot.to_json(),'input_snapshot.json',mime='application/json')
        if report.issues:
            with st.expander(tr('Chi tiết kiểm tra')):report_ui(report)

    selected=planned_blocks.get(st.session_state.pop('planned_click',None))
    if selected is not None:
        deadline_task=next((task for task in context.tasks if task.id==selected.ref_id),None) if selected.kind=='deadline' else None
        fixed_id=meta.fixed_ui_ids.get(selected.ref_id.split('@',1)[0]) if selected.kind=='fixed' else None
        scheduled_task_details(selected,preview_data.window.week_start,deadline_task,s.data._tasks.get(fixed_id))
    elif planned_events is None and st.session_state.get('edit_request'):
        editor(*st.session_state.edit_request)

banner(st.session_state.page)
nav_input,nav_preview,account_col,language_col,theme_col=st.columns([1.2,1.5,2,1.3,1])
with account_col:
    who,out=st.columns([2,1.2],vertical_alignment='center')
    who.markdown(f'👤 **{current_user.full_name}**')
    if out.button('Đăng xuất',key='logout_button',use_container_width=True):logout()
if nav_input.button(tr('Nhập dữ liệu'),type='primary' if st.session_state.page=='input' else 'secondary'):
    st.session_state.page='input';refresh()
if nav_preview.button(tr('Xem trước lịch'),type='primary' if st.session_state.page=='preview' else 'secondary'):
    st.session_state.page='preview';refresh()

if theme_col.button(tr('☾ Tối' if mode=='light' else '☀ Sáng'),key='theme_toggle',use_container_width=True):
    st.session_state.ui_theme='dark' if mode=='light' else 'light'
    st.query_params['theme']=st.session_state.ui_theme
    st.rerun()

def change_language():
    st.session_state.ui_language=st.session_state.language_picker
    st.query_params['lang']=st.session_state.ui_language

language_col.segmented_control(tr('Ngôn ngữ'),['vi','en'],default=language(),format_func=lambda value:'Vie' if value=='vi' else 'Eng',selection_mode='single',required=True,key='language_picker',on_change=change_language,label_visibility='collapsed',width='stretch')

if st.session_state.notes:
    with st.expander(tr('Thông báo về dữ liệu đã mở')):
        for note in st.session_state.notes:st.info(tr(note))
if s.repository.blocked:
    st.error(tr('File nháp được bảo vệ. Chọn file mới để tiếp tục.'))
    if st.button(tr('Dùng file nháp mới')):
        s.repository=JsonFileRepository(user_data_dir(current_user.id)/f'draft_{datetime.now():%Y%m%d_%H%M%S}.json');st.session_state.notes=[];refresh()
    st.stop()
if st.session_state.old_week:
    st.warning(tr('File nháp đang dùng tuần cũ. Bạn muốn giữ tuần hay chuyển sang tuần hiện tại?'))
    a,b=st.columns(2)
    if a.button(tr('Giữ tuần cũ')):st.session_state.old_week=False;refresh()
    if b.button(tr('Chuyển sang tuần hiện tại')):
        now=datetime.combine(date.today()-timedelta(days=date.today().weekday()),time.min);save_settings(replace(s.data.window,week_start=now.date(),now=now),now);st.session_state.old_week=False;refresh()
    st.stop()

if st.session_state.page=='input':
    with st.container(border=True,key='settings_card'):
        st.subheader(tr('Thiết lập chung'))
        with st.form('settings'):
            w,a,b=st.columns([2,1,1])
            week=w.date_input(tr('Tuần lập lịch (chọn Thứ Hai)'),s.data.window.week_start,format='DD/MM/YYYY')
            ss=a.text_input(tr('Bắt đầu ngủ mặc định'),hh(s.data.window.sleep.start));se=b.text_input(tr('Kết thúc ngủ mặc định'),hh(s.data.window.sleep.end))
            st.caption(tr('Giờ ngủ được kẻ sọc trên lịch, không cần nhập thành công việc.'))
            if st.form_submit_button(tr('Áp dụng thiết lập')):
                try:
                    if week.weekday()!=0:raise ValueError('Hãy chọn ngày Thứ Hai.')
                    sleep_range=TimeRange(DateTimeParser.time(ss),DateTimeParser.time(se,True));save_settings(PlanningWindow(week,datetime.combine(week,time.min),SleepWindow(sleep_range.start,sleep_range.end)),datetime.combine(week,time.min));refresh()
                except ValueError as ex:st.error(tr(str(ex)))
    a,b,c=st.columns(3)
    if a.button(tr('Dữ liệu mẫu')):
        st.session_state.ask_sample=True
    if b.button(tr('Hoàn tác'),disabled=not s.history):s.undo();refresh()
    if c.button(tr('Xóa toàn bộ')):st.session_state.ask_clear=True
    if st.session_state.get('ask_sample'):
        st.warning(tr('Nạp mẫu sẽ thay dữ liệu hiện tại; có thể hoàn tác. Các hạn chót mẫu được dời sang tuần tới để dùng với giờ hiện tại.'))
        if st.button(tr('Xác nhận nạp mẫu')):
            candidate=SampleDataProvider().demo();s.repository.save(candidate,None);s.history.append(s.data);s.data=candidate;s.now_override=None;st.session_state.ask_sample=False;refresh()
    if st.session_state.get('ask_clear'):
        if st.button(tr('Xác nhận xóa toàn bộ')):
            candidate=ScheduleInput(s.data.window);s.repository.save(candidate,s.now_override);s.history.append(s.data);s.data=candidate;st.session_state.ask_clear=False;refresh()
    table_errors=False;report=s.review()
    for fixed,title in ((True,'A. Việc cố định'),(False,'B. Việc có deadline')):
        tasks=s.data.fixed_tasks if fixed else s.data.deadline_tasks
        with st.expander(tr(f'{title} · {len(tasks)} việc'),expanded=True,key=f'table_card_{fixed}'):
            if st.button(tr('+ Thêm bằng form'),key=f'add_{fixed}',type='primary'):st.session_state.edit_request=(fixed,None)
            if fixed:
                from schedule_input.ui.hcmus_import import render_hcmus_import

                if render_hcmus_import(s, language()):
                    refresh()
            event=render_table(tasks,fixed,report,mode,st.session_state.rev,language())
            if event and event.get('nonce')!=st.session_state.get(f'table_event_{fixed}'):
                st.session_state[f'table_event_{fixed}']=event['nonce']
                if event['action']=='edit':st.session_state.edit_request=(fixed,event['id'])
                elif event['action']=='remove':s.remove(event['id']);refresh()
                elif event['action']=='submit':
                    result=s.submit(event['raw'],fixed)
                    if result.has_errors():st.session_state[f'table_error_{fixed}']=result
                    else:st.session_state.pop(f'table_error_{fixed}',None);refresh()
            error=st.session_state.get(f'table_error_{fixed}')
            if error:
                table_errors=True;report_ui(error)
                st.caption(tr('Thay đổi chưa được lưu. Sửa lại ô hoặc hủy thay đổi.'))
                if st.button(tr('Hủy thay đổi chưa hợp lệ'),key=f'discard_{fixed}'):
                    st.session_state.pop(f'table_error_{fixed}',None);refresh()
    with st.expander(tr('Nhập CSV')):
        from schedule_input.ui.csv_help import render_csv_help
        render_csv_help(s.data.window,language())
        upload=st.file_uploader(tr('Chọn CSV UTF-8'),type=['csv'])
        st.download_button('Xuất tất cả task CSV' if language()=='vi' else 'Export all tasks as CSV',
                           CsvXlsxGateway().write_mixed_rows(s.data),file_name='tasks.csv',mime='text/csv',key='export_all_csv')
        if upload:
            try:
                candidate,results,unknown=ImportExportService().preview_mixed(s,upload.getvalue())
                if unknown:st.info(tr('Bỏ qua cột: '+', '.join(unknown)))
                for line,report in results:
                    if report.issues:st.write(tr(f'Dòng {line}'));report_ui(report)
                valid=sum(not report.has_errors() for _,report in results)
                if st.button(tr(f'Nhập {valid} dòng hợp lệ'),disabled=valid==0):
                    s.repository.save(candidate,s.now_override);s.history.append(s.data);s.data=candidate;refresh()
            except (ValueError,UnicodeError) as ex:st.error(tr(str(ex)))
    report=s.review()
    with st.container(border=True,key="footer_card"):
        a,b=st.columns([3,2])
        with a:status_badges(report)
        if b.button(tr('Xác nhận → Xem trước lịch'),key='confirm_input',type='primary',disabled=report.has_errors() or table_errors):st.session_state.page='preview';refresh()
        if report.issues:
            with st.expander(tr('Chi tiết kiểm tra dữ liệu')):report_ui(report)
else:
    preview_panel()

if st.session_state.page=='input' and st.session_state.get('edit_request'):editor(*st.session_state.edit_request)
