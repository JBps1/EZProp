import json
import math
import logging
import os
import subprocess
import tempfile
import threading
from dataclasses import asdict, replace
from html import escape
from pathlib import Path

import streamlit as st

from clip_export import ASPECT_RATIOS, CAPTION_MODES, choose_folder, export_stem, prepare_export, save_export
from feeds import (
    ArchiveIndex, FEEDS, HISTORY_FOCUSES, RIGHT_LEANING_ARCHIVES, TOPICS, VIDEO_ARCHIVES,
    collect_feeds, collect_followed_feeds, collect_video_catalog, followed_articles, group_stories,
    snapshot_details, snapshot_selection,
)
from discovery_publishers import (
    Publisher, deep_discover_publishers, discover_publishers, load_publishers, update_publishers,
)
from pipeline import (
    FPS, IDEOLOGIES, RESOLUTIONS, ClipSettings, ExportSettings, active_speaker_color, clip_file,
    project_settings, read_json, render_is_current, write_json,
)
from publisher_articles import article_feed_url
from xml.etree.ElementTree import ParseError
from jobs import STAGE_LABELS, active_job, enqueue, list_jobs, restore_source, retry_job, trash_source, trashed_sources
from publishing import (
    DESTINATIONS, RETRYABLE, Buffer, clean_rejected, labeled_clips, queue, read_review,
    review_decision, save_destinations, save_review, submit_drafts,
)
from workspace import COOKIE, LOCAL_OWNER, local_mode, project_root, session_owner, sign_out
from youtube import link_thumbnail, search_youtube, video_id, youtube_url

PLAYBACK_CONTROLS = Path(__file__).with_name("playback_controls.html")
SAMPLE_VIDEO = Path(__file__).with_name("sample.mp4")
APP_NAME = "EzProp"

st.set_page_config(page_title=APP_NAME, layout="wide")
st.html(Path(__file__).with_name("studio.css"))


@st.cache_resource
def processing_lock():
    return threading.Lock()


def current_owner():
    return LOCAL_OWNER if local_mode() else session_owner(st.context.cookies.get(COOKIE))


def preview_video(path, width, label):
    st.html(
        f'<video controls preload="metadata" width="{width}" '
        f'src="/private-media/{path.parent.name}/{path.name}" aria-label="{escape(label)}"></video>'
    )


def format_time(seconds, precise=False):
    tenths = round(seconds * 10) % 10
    if precise:
        seconds = round(seconds * 10) / 10
    whole = int(seconds)
    hours, remainder = divmod(whole, 3600)
    minutes, seconds = divmod(remainder, 60)
    clock = f"{hours}:{minutes:02}:{seconds:02}" if hours else f"{minutes:02}:{seconds:02}"
    return f"{clock}.{tenths}" if precise else clock


def source_name(metadata):
    return metadata.get("display_name") or Path(metadata["name"]).stem


def open_source(source_id):
    st.session_state["source_selection"] = source_id
    st.session_state["page"] = "Review"


def saved_picks(project):
    path = project / "picks.json"
    return read_json(path) if path.exists() else None


def source_summary(metadata, picks):
    kind = "YouTube" if metadata.get("youtube_id") else metadata.get("link_host", "MP4")
    details = [kind, format_time(metadata["duration"])]
    if ideology := metadata.get("ideology"):
        details.append(ideology)
    if picks is None:
        details.append("Processing incomplete")
    else:
        count = len(picks)
        details.append(f"{count} {'clip' if count == 1 else 'clips'}")
    st.html(
        f'<div class="source-summary"><h3>{escape(source_name(metadata))}</h3>'
        f'<p>{escape(" · ".join(details))}</p></div>'
    )


@st.dialog("Move source to Trash?")
def confirm_source_deletion(project_id, name):
    st.text(name)
    st.write("This moves the source, its clips, and review history out of your library into Trash.")
    cancel, confirm = st.columns(2)
    if cancel.button("Cancel", width="stretch"):
        st.rerun()
    if confirm.button("Move to Trash", type="primary", width="stretch"):
        account = current_owner()
        if account is None:
            st.rerun()
        try:
            trash_source(account, project_id)
        except ValueError as error:
            st.error(str(error))
        except OSError:
            st.error("EzProp couldn't move the source. Close any open previews and try again.")
        else:
            if st.session_state.get("source_selection") == project_id:
                st.session_state.pop("source_selection", None)
            st.session_state["source_deleted"] = True
            st.rerun()


def source_library(projects):
    st.title("Saved videos")
    if st.session_state.pop("source_deleted", False):
        st.toast("Source moved to Trash.")
    if st.toggle("Show deleted videos", key="show_source_trash"):
        trashed = trashed_sources(owner)
        if not trashed:
            st.info("Trash is empty.")
        for entry in trashed:
            with st.container(horizontal=True, horizontal_alignment="distribute"):
                st.text(source_name(read_json(entry / "source.json")))
                if st.button("Restore source", key=f"restore-{entry.name}"):
                    try:
                        restore_source(owner, entry.name)
                    except (ValueError, OSError) as error:
                        st.error(str(error))
                    else:
                        st.rerun()
        return
    if not projects:
        st.info("Add a recording to start your clip library.")
        st.button("Add video", type="primary", on_click=open_upload)
        return

    with st.container(key="source-library"):
        search, order = st.columns([3, 1], vertical_alignment="bottom")
        query = search.text_input(
            "Search saved videos", placeholder="Search titles or links", live=True,
        ).strip().casefold()
        sort = order.selectbox("Sort by", ["Recently added", "Name A–Z"])
        matches = [
            (project, metadata) for project, metadata in projects.items()
            if any(query in value.casefold() for value in (
                source_name(metadata), metadata["name"], metadata.get("url", ""),
            ))
        ]
        if sort == "Name A–Z":
            matches.sort(key=lambda item: source_name(item[1]).casefold())
        if not matches:
            st.info("No saved videos match your search.")
            return

        for project, metadata in matches:
            with st.container(border=True):
                title, action, remove = st.columns([4, 1.35, 1.15], vertical_alignment="center")
                with title:
                    source_summary(metadata, saved_picks(project))
                action.button(
                    "Review clips", key=f"open-{project.name}",
                    width="stretch", on_click=open_source, args=(project.name,),
                )
                if remove.button("Move to Trash", key=f"delete-{project.name}", width="stretch"):
                    confirm_source_deletion(project.name, source_name(metadata))


def set_page(page):
    st.session_state["page"] = page


def open_upload():
    open_story_source("", "Upload MP4")


def open_story_source(url, method):
    st.session_state["add_source_url"] = url
    st.session_state["source_method"] = method
    set_page("Add Source")


@st.cache_data(ttl=1800, show_spinner=False)
def feed_snapshot(include_pbs, followed=()):
    stories, unavailable = collect_feeds(include_pbs=include_pbs)
    if followed:
        extra, failed = collect_followed_feeds(followed)
        return group_stories((*extra, *stories)), [*unavailable, *failed]
    return stories, unavailable


@st.cache_resource(show_spinner=False)
def video_catalog_index():
    return ArchiveIndex(collect_video_catalog)


@st.fragment(run_every=1.5)
def archive_refresh_status(include_pbs, followed, displayed_version):
    (_, loading, version, _) = video_catalog_index().peek(include_pbs, followed)
    if not loading or version != displayed_version:
        st.rerun()
    st.caption("Checking more archive sources. You can use the results already shown.")


def archive_seed(followed):
    current_follow_names = {item.name for item in followed}
    return tuple(story for story in st.session_state.get("archive_feed_seed", ())
                 if story.recording and (not story.followed or story.source in current_follow_names))



def set_content_page(page):
    st.session_state["content-page"] = page


def discovery_story_header(story, details):
    thumbnail = link_thumbnail(story.thumbnail)
    if not thumbnail and story.recording:
        try:
            thumbnail = link_thumbnail(None, video_id(story.recording))
        except ValueError:
            pass
    label = "VIDEO" if story.recording else "ARTICLE"
    picture = (f'<img src="{escape(thumbnail, quote=True)}" alt="" loading="lazy" referrerpolicy="no-referrer">'
               if thumbnail else "")
    with st.container(horizontal=True, vertical_alignment="center", wrap=True):
        with st.container(width=144):
            st.html(f'<div class="discover-preview"><span>{label}</span>{picture}</div>')
        with st.container(width="stretch"):
            st.text(story.title)
            st.caption(" · ".join(details))


def archives_panel(followed=()):
    is_local = local_mode()
    result, loading, version, error = video_catalog_index().get(
        is_local, followed, seed=archive_seed(followed),
        refresh=st.session_state.pop("archive_refresh_requested", False),
    )
    stories, unavailable_feeds, unavailable_archives = result
    if loading:
        archive_refresh_status(is_local, followed, version)
    elif error:
        st.caption("Some archive checks could not finish. Use Refresh to retry.")
    publishers = sorted({story.source for story in stories}, key=str.casefold)
    search, topics, sources, order = st.columns([2, 1, 1, 1.25])
    query = search.text_input(
        "Search recordings", placeholder="Search headlines, videos, or publishers",
        key="content-query", on_change=set_content_page, args=(1,),
    ).casefold().split()
    topic = topics.selectbox(
        "Topic", ("All topics", *TOPICS), key="content-topic", on_change=set_content_page, args=(1,),
    )
    publisher = sources.selectbox(
        "Publisher", ("All publishers", *publishers), key="content-publisher", on_change=set_content_page, args=(1,),
    )
    sort_order = order.selectbox(
        "Sort order", ("Right-leaning first", "No political preference"),
        key="content-sort", on_change=set_content_page, args=(1,),
    )
    history_focus = "All history"
    if topic == "History":
        history_focus = st.selectbox(
            "History focus", (history_focus, *HISTORY_FOCUSES), width=340,
            key="content-history-focus", on_change=set_content_page, args=(1,),
        )
    if unavailable_feeds or unavailable_archives:
        with st.expander("Some sources are temporarily unavailable"):
            if unavailable_feeds:
                st.text("Article feeds · " + ", ".join(unavailable_feeds))
            if unavailable_archives:
                st.text("Video archives · " + ", ".join(unavailable_archives))
    matches = [
        story for story in stories
        if story.recording and (topic in {"All topics", story.topic} or (topic == "History" and story.history_tags))
        and (history_focus == "All history" or history_focus in story.history_tags)
        and (publisher == "All publishers" or story.source == publisher)
        and all(term in " ".join((story.title, story.source, *story.history_tags)).casefold() for term in query)
    ]
    if not matches:
        if loading:
            st.info("Waiting for matching recordings. New results will appear as sources respond.")
        else:
            st.info("No recordings match these filters." if stories else "No recordings are available right now.")
        return

    if sort_order == "Right-leaning first":
        matches.sort(key=lambda story: story.source not in RIGHT_LEANING_ARCHIVES)

    page_size = 25
    pages = math.ceil(len(matches) / page_size)
    page = min(st.session_state.get("content-page", 1), pages)
    if st.session_state.get("content-page") != page:
        set_content_page(page)
    start = (page - 1) * page_size
    end = min(start + page_size, len(matches))
    result_publishers = len({story.source for story in matches})
    publisher_label = "publisher" if result_publishers == 1 else "publishers"
    with st.container(horizontal=True, horizontal_alignment="distribute", vertical_alignment="center"):
        st.caption(f"{start + 1:,}–{end:,} of {len(matches):,} recordings · {result_publishers:,} {publisher_label}")
        if pages > 1:
            with st.container(horizontal=True):
                st.button("Previous", key="content-previous", disabled=page == 1, on_click=set_content_page,
                          args=(page - 1,))
                st.number_input("Page number", 1, pages, step=1, key="content-page", width=110,
                                label_visibility="collapsed")
                st.button("Next", key="content-next", disabled=page == pages, on_click=set_content_page,
                          args=(page + 1,))
    for index, story in enumerate(matches[start:end], start):
        with st.container(key=f"studio-card-story-{index}", border=True):
            details = [story.source, "History" if topic == "History" else story.topic, *story.history_tags]
            if story.source in RIGHT_LEANING_ARCHIVES:
                details.append("Right-leaning publisher")
            if story.published:
                details.append(story.published.strftime("%b %d, %Y"))
            discovery_story_header(story, details)
            with st.container(horizontal=True):
                if story.url != story.recording:
                    st.link_button("Read article", story.url, type="tertiary")
                st.link_button("Watch recording", story.recording, type="tertiary")
                if is_local:
                    st.button("Use this video", key=f"story-link-{index}", on_click=open_story_source,
                              args=(story.recording, "Link"))
                st.button("Upload recording", key=f"story-upload-{index}", on_click=open_story_source,
                          args=(story.recording, "Upload MP4"))
            if story.related:
                with st.expander("Related coverage"):
                    for source, url in story.related:
                        st.link_button(source, url, type="tertiary")


def refresh_discovery():
    feed_snapshot.clear()
    st.session_state['archive_refresh_requested'] = True
    home_snapshot.clear()
    set_content_page(1)
    st.session_state["finder_limit"] = 30
    st.session_state["discovery_notice"] = "Requested fresh results from the current sources."


def current_followed():
    if not local_mode():
        return ()
    try:
        return load_publishers(DATA.parent / "followed-publishers.json")
    except (OSError, ValueError):
        st.warning("Couldn't read followed publishers. Your saved list was not changed.")
        return None


def publisher_panel(path, followed):
    def change_follow(item, topic=None):
        try:
            if topic is None:
                update_publishers(path, remove=item.channel_id)
            else:
                update_publishers(path, follow=Publisher(item.channel_id, item.name, topic))
        except (OSError, ValueError) as error:
            action = "unfollow" if topic is None else "follow"
            reason = str(error) if isinstance(error, ValueError) else "Couldn't save your followed publishers."
            st.session_state["publisher_action_error"] = f"Couldn't {action}: {reason}"

    with st.expander("Find new publishers", key="publisher-finder-open", on_change="rerun"):
        if message := st.session_state.pop("publisher_action_error", None):
            st.warning(message)
        st.caption("Search YouTube channels by topic. Only follow the publishers you choose.")
        with st.form("publisher-search"):
            query = st.text_input("Topic or publisher name", max_chars=120,
                                  placeholder="For example, archaeology documentaries")
            quick, deep = st.columns(2)
            submitted = quick.form_submit_button("Find publishers", type="primary")
            deeper = deep.form_submit_button("Deep search", help="Try several versions of the topic for up to 40 channels. Takes longer.")
        if submitted or deeper:
            st.session_state.pop("publisher_candidates", None)
            st.session_state.pop("publisher_search_summary", None)
            try:
                with st.spinner("Looking for publishers on YouTube"):
                    exclusions = dict(
                        excluded_names=(*FEEDS, *VIDEO_ARCHIVES),
                        excluded_ids=tuple(item.channel_id for item in followed),
                        excluded_handles=tuple(channel for _, channel in VIDEO_ARCHIVES.values()),
                    )
                    if deeper:
                        result = deep_discover_publishers(query, **exclusions)
                        candidates = result.publishers
                        st.session_state["publisher_search_summary"] = (result.searches, result.failures)
                    else:
                        candidates = discover_publishers(query, **exclusions)
            except (ValueError, RuntimeError) as error:
                st.warning(str(error))
            else:
                st.session_state["publisher_candidates"] = candidates

        known = {item.channel_id for item in followed}
        candidates = st.session_state.get("publisher_candidates")
        if candidates is not None:
            available = [item for item in candidates if item.channel_id not in known]
            if summary := st.session_state.get("publisher_search_summary"):
                searches, failures = summary
                st.caption(f"{len(available)} new channels from {searches - failures} of {searches} searches.")
                if failures:
                    st.info("Some searches didn't respond. Showing results from the ones that worked.")
            if not candidates:
                st.info("No new channels found for this search. Try a different topic or channel name.")
            else:
                topic = st.selectbox("File followed channels under", ("Other", *TOPICS), key="publisher-follow-topic")
                for item in candidates:
                    with st.container(horizontal=True, key=f"publisher-result-{item.channel_id}"):
                        st.text(item.name)
                        st.link_button("View channel", item.url)
                        st.button("Following" if item.channel_id in known else "Follow",
                                  key=f"follow-{item.channel_id}", disabled=item.channel_id in known,
                                  on_click=change_follow, args=(item, topic))

        if followed:
            st.markdown("**Followed publishers**")
            for item in followed:
                with st.container(horizontal=True):
                    st.text(item.name)
                    st.link_button("View channel", item.url)
                    st.button("Unfollow", key=f"unfollow-{item.channel_id}",
                              on_click=change_follow, args=(item,))

            with st.form("publisher-article-feed", clear_on_submit=True):
                target = st.selectbox("Publisher for articles", tuple(item.channel_id for item in followed),
                                      format_func=lambda key: next(item.name for item in followed if item.channel_id == key))
                rss = st.text_input("Publisher’s official article RSS or Atom URL", max_chars=1000,
                                    help="Paste the final public HTTPS feed URL, not the website homepage.")
                save = st.form_submit_button("Add article feed")
                remove = st.form_submit_button("Remove article feed")
            if save or remove:
                item = next(item for item in followed if item.channel_id == target)
                try:
                    url = article_feed_url(rss) if save else ""
                    if save and not url:
                        raise ValueError("Paste the publisher's RSS or Atom URL.")
                    if save and not followed_articles(replace(item, article_feed=url)):
                        raise ValueError("The feed didn't return any article links on the publisher's site.")
                    update_publishers(path, articles=(target, url))
                except (OSError, ParseError, ValueError) as error:
                    st.warning(str(error) if isinstance(error, ValueError) else "Couldn't add or read the article feed.")
                else:
                    st.session_state["discovery_notice"] = ("Article feed added to Discover and Today’s snapshot."
                                                            if save else "Article feed removed.")
                    st.session_state["find-content-show"] = "All"
                    st.rerun()


def find_content_panel():
    heading, actions = st.columns([4, 1], vertical_alignment="center")
    heading.title("Discover")
    is_local = local_mode()
    followed = ()
    if is_local:
        actions.button("Refresh", on_click=refresh_discovery,
                       help="Fetch current posts and recordings instead of using the 30-minute cache.")
        if notice := st.session_state.pop("discovery_notice", None):
            st.caption(notice)
        followed = current_followed()
        if followed is not None:
            publisher_panel(DATA.parent / "followed-publishers.json", followed)
        followed = followed or ()
        with st.expander("Search videos"):
            video_search_panel()
    if st.radio("Browse", ("Public feeds", "Video archives"), horizontal=True) == "Video archives":
        archives_panel(followed)
        return
    left, right = st.columns([2, 1])
    query = left.text_input("Search stories", placeholder="Search headlines or publishers").casefold().split()
    topic = right.selectbox("Topic", ("All topics", *TOPICS))
    with st.spinner("Loading public feeds"):
        stories, unavailable = feed_snapshot(local_mode(), followed)
    st.session_state['archive_feed_seed'] = tuple(stories)
    if unavailable:
        st.caption("Feeds currently unavailable: " + ", ".join(unavailable))

    left, right = st.columns([2, 1])
    view = left.radio(
        "Show", ("With video links", "Story leads", "All"), horizontal=True, key="find-content-show",
        help="A video link still needs a playback and usage-rights check.",
    )
    publishers = sorted({story.source for story in stories} | {item.name for item in followed}, key=str.casefold)
    publisher = right.selectbox(
        "Publisher", ("All publishers", "Right-leaning / libertarian", *publishers),
        help="The grouping describes publishers, not the viewpoint of every video.",
    )
    right_leaning = {"Fox News", "Sky News Australia", "ReasonTV"}
    matches = [
        story for story in stories
        if (topic == "All topics" or story.topic == topic)
        and (publisher == "All publishers" or story.source == publisher
             or (publisher == "Right-leaning / libertarian" and story.source in right_leaning))
        and (view == "All" or bool(story.recording) == (view == "With video links"))
        and all(term in f"{story.title} {story.source}".casefold() for term in query)
    ]
    if view == "All":
        matches.sort(key=lambda story: bool(story.recording), reverse=True)
    filters = (tuple(query), topic, view, publisher)
    page_size = 30
    if st.session_state.get("finder_filters") != filters:
        st.session_state.finder_filters = filters
        st.session_state.finder_limit = page_size
    if not matches:
        st.info("No stories match these filters." if stories else "No feed items are available right now.")
        return

    limit = st.session_state.finder_limit
    st.caption(f"Showing {min(limit, len(matches))} of {len(matches)} results")
    for index, story in enumerate(matches[:limit]):
        with st.container(border=True):
            details = [story.source, story.topic]
            if story.published:
                details.append(story.published.strftime("%b %d, %Y"))
            discovery_story_header(story, details)
            with st.container(horizontal=True):
                st.link_button("Read source", story.url, type="tertiary")
                if story.recording:
                    st.link_button("Watch recording", story.recording, type="tertiary")
                    if local_mode():
                        st.button("Use this video", key=f"story-link-{index}", on_click=open_story_source,
                                  args=(story.recording, "Link"))
                st.button("Upload recording", key=f"story-upload-{index}", on_click=open_story_source,
                          args=(story.recording or story.url, "Upload MP4"))
            if story.related:
                with st.expander("Related coverage"):
                    for source, url in story.related:
                        st.link_button(source, url, type="tertiary")


    if limit < len(matches):
        def load_more():
            st.session_state.finder_limit += page_size

        st.button("Load more", on_click=load_more, key="finder_load_more")


def home_panel(projects):
    st.title("Home")
    with st.container(border=True):
        st.subheader("Make clips from a video")
        if local_mode():
            with st.form("prepare-link", border=False):
                link, action = st.columns([1, 0.22], vertical_alignment="bottom")
                url = link.text_input("Video link", placeholder="Paste a video URL")
                prepare = action.form_submit_button("Continue", type="primary", width="stretch")
            if prepare and url.strip():
                open_story_source(url.strip(), "Link")
                st.rerun()
        with st.container(horizontal=True):
            st.button(
                "Upload MP4", type="secondary" if local_mode() else "primary",
                icon=":material/upload:", on_click=open_upload,
            )
            if not projects and local_mode() and SAMPLE_VIDEO.is_file():
                st.button("Try a sample", type="tertiary", on_click=open_story_source, args=("", "Sample"))

    home_feeds()
    if projects:
        recent_videos(projects)


def recent_videos(projects):
    with st.container(horizontal=True, horizontal_alignment="distribute", vertical_alignment="center"):
        st.subheader("Recent videos")
        st.button(
            "View saved videos", icon=":material/folder_open:", type="tertiary",
            on_click=set_page, args=("Saved",),
        )

    recent = []
    for project, metadata in list(projects.items())[:3]:
        picks = saved_picks(project)
        review = read_review(project)["clips"]
        videos = (clip_file(project, clip["id"]) for clip in picks or []
                  if review_decision(review.get(str(clip["id"]), {})) != "Trash")
        preview = next((video for video in videos if video.is_file()), None)
        recent.append((project, metadata, picks, preview))
    if any(preview for _, _, _, preview in recent):
        st.html(PLAYBACK_CONTROLS, unsafe_allow_javascript=True)
    with st.container(key="home-recent"):
        for column, (project, metadata, picks, preview) in zip(st.columns(len(recent)), recent):
            with column, st.container(border=True):
                source_summary(metadata, picks)
                st.button(
                    "Review clips", key=f"recent-{project.name}", width="stretch",
                    on_click=open_source, args=(project.name,),
                )
                if preview:
                    with st.container(horizontal=True, horizontal_alignment="center"):
                        preview_video(preview, 156, f"Clip preview from {source_name(metadata)}")


@st.cache_data(ttl=1800, show_spinner=False)
def home_snapshot(stories):
    return snapshot_details(stories)


def engagement_text(counts, *, include_dislikes=False):
    fields = [("view_count", "views"), ("like_count", "likes")]
    if include_dislikes:
        fields.append(("dislike_count", "dislikes"))
    return " · ".join(
        f"{count:,} {label}"
        for field, label in fields if type(count := counts.get(field)) is int and count >= 0
    )


def home_feeds():
    with st.container(horizontal=True, horizontal_alignment="distribute", vertical_alignment="center"):
        st.subheader("Today’s snapshot")
        st.button("Open Discover", type="tertiary", on_click=set_page, args=("Find Content",))
    with st.spinner("Loading the latest videos and articles"):
        stories, _ = feed_snapshot(local_mode(), current_followed() or ())
        videos = snapshot_selection(stories, recording=True)
        articles = snapshot_selection(stories, recording=False)
        entries = home_snapshot(tuple(videos + articles)) if stories else []
    if not entries:
        st.caption("Public feeds are temporarily unavailable.")
        return

    with st.container(key="home-snapshot"):
        for column, group, heading in zip(st.columns(2), (entries[:len(videos)], entries[len(videos):]),
                                          ("Videos", "Articles")):
            if not group:
                continue
            with column:
                st.markdown(f"#### {heading}")
                for index, story in enumerate(group):
                    date = story.published.strftime("%b %d, %Y") if story.published else ""
                    byline = " · ".join(filter(None, (story.source, date)))
                    counts = engagement_text({"view_count": story.view_count, "like_count": story.like_count})
                    thumbnail = (
                        f'<img src="{escape(story.thumbnail)}" alt="" loading="lazy" decoding="async" '
                        'referrerpolicy="no-referrer">'
                        if story.thumbnail else ""
                    )
                    metadata = f'<span class="snapshot-metrics">{escape(counts)}</span>' if story.recording and counts else ""
                    with st.container(border=True):
                        st.html(
                            f'<a class="snapshot-item" href="{escape(story.recording or story.url)}" '
                            'target="_blank" rel="noopener noreferrer">'
                            f'<span class="snapshot-thumbnail" aria-hidden="true">{thumbnail}</span>'
                            f'<span class="snapshot-copy"><strong>{escape(story.title)}</strong>'
                            f'<span class="snapshot-byline">{escape(byline)}</span>{metadata}</span></a>'
                        )
                        if story.recording and local_mode():
                            st.button("Use this video", key=f"home-story-{index}", type="tertiary",
                                      on_click=open_story_source, args=(story.recording, "Link"))


def source_settings(defaults):
    clips = ClipSettings(**defaults.get("clips", {}))
    export = ExportSettings.from_saved(defaults.get("export", {}))
    draft = st.session_state.get("source_settings_version", 0)
    left, right = st.columns([2, 1], gap="large")
    with left:
        st.subheader("Clip generation")
        perspectives = (*IDEOLOGIES, "")
        default_ideology = clips.ideology if clips.ideology in IDEOLOGIES else ""
        ideology = st.selectbox(
            "Ideology or worldview", perspectives, index=perspectives.index(default_ideology),
            format_func=lambda value: value or "No preference", key=f"ideology-{draft}",
            help="Prioritizes relevant moments and guides hooks and post copy.",
        )
        minimum, maximum = st.slider(
            "Clip length range (seconds)", 5, 120, (clips.minimum, clips.maximum),
            key=f"clip-length-{draft}",
            help="Clips end at a sentence boundary when possible.",
        )
        count = st.slider(
            "Target clip count", 1, 20, clips.count,
            key=f"clip-count-{draft}",
            help="EzProp may return fewer clips when fewer moments meet the selection criteria.",
        )
        st.subheader("Export")
        resolution = st.selectbox(
            "Resolution", list(RESOLUTIONS), index=list(RESOLUTIONS).index(export.resolution),
            key=f"resolution-{draft}",
        )
        framings = ["Auto speaker tracking", "Center crop", "Fit full source"]
        framing = st.selectbox(
            "Framing", framings, index=framings.index(export.framing),
            key=f"framing-{draft}",
            help="Auto speaker tracking crops the vertical clip around the visible speaker.",
        )
        st.subheader("Captions")
        captions = st.toggle("Burn captions into video", export.captions, key=f"captions-{draft}")
        text, highlight = st.columns(2)
        text_color = text.color_picker("Text color", export.text_color, disabled=not captions,
                                       key=f"text-color-{draft}")
        highlight_color = highlight.color_picker(
            "Default active word color", export.highlight_color, disabled=not captions,
            key=f"highlight-{draft}",
        )
        speaker_colors = st.toggle(
            "Use different colors for each speaker", export.speaker_colors, disabled=not captions,
            key=f"speaker-colors-{draft}",
            help="EzProp listens for distinct voices in each clip. The first two voices get their own "
                 "colors and a lighter shade for the active word. Other captions use the default colors.",
        )
        first_speaker, second_speaker = st.columns(2)
        first_speaker_color = first_speaker.color_picker(
            "Speaker 1", export.first_speaker_color, disabled=not (captions and speaker_colors),
            key=f"speaker-one-{draft}",
        )
        second_speaker_color = second_speaker.color_picker(
            "Speaker 2", export.second_speaker_color, disabled=not (captions and speaker_colors),
            key=f"speaker-two-{draft}",
        )
        font_size = st.slider("Text size", 32, 72, export.font_size, disabled=not captions,
                              key=f"font-size-{draft}")
        bottom_margin = st.slider(
            "Distance from bottom (%)", 5, 45, round(export.bottom_margin / 12.8), disabled=not captions,
            key=f"bottom-margin-{draft}",
        )
    with right:
        st.subheader("Caption preview")
        if captions and speaker_colors:
            first_preview, second_preview = st.columns(2)
            with first_preview:
                caption_preview(first_speaker_color, bottom_margin, font_size,
                                active_speaker_color(first_speaker_color), "Speaker 1")
            with second_preview:
                caption_preview(second_speaker_color, bottom_margin, font_size,
                                active_speaker_color(second_speaker_color), "Speaker 2")
        elif captions:
            caption_preview(text_color, bottom_margin, font_size, highlight=highlight_color)
        else:
            st.caption("Captions are off.")

    destinations = st.multiselect(
        "Publishing destinations", list(DESTINATIONS),
        default=defaults.get("destinations", []), format_func=DESTINATIONS.get,
        key=f"destinations-default-{draft}",
    )
    margin = (export.bottom_margin if bottom_margin == round(export.bottom_margin / 12.8)
              else round(bottom_margin * 12.8))
    settings = ExportSettings(
        resolution, framing, captions, text_color.upper(), highlight_color.upper(),
        font_size, margin, speaker_colors, first_speaker_color.upper(), second_speaker_color.upper(),
    )
    return {"clips": asdict(ClipSettings(minimum, maximum, count, ideology)),
            "export": asdict(settings), "destinations": destinations}


def caption_preview(color, bottom_margin, font_size, highlight="", speaker=""):
    sample = ""
    label = "Caption styling preview"
    if highlight:
        label = f"{speaker} caption preview" if speaker else label
        active = f'<span style="color:{highlight}">{{}}</span>'
        words = (
            "LET’S " + active.format("BEGIN") if speaker == "Speaker 1" else
            "I " + active.format("AGREE") if speaker else
            f'YOUR {active.format("CAPTIONS")} HERE'
        )
        sample = f"""
            <div style="position:absolute;bottom:{bottom_margin}%;left:9%;right:14%;
                text-align:center;font:700 clamp(8px, {font_size / 7.2:.2f}cqw, 20px) Arial;
                color:{color};paint-order:stroke fill;-webkit-text-stroke:2px #101210">
                {words}
            </div>
        """
    st.html(f"""
        <div role="img" aria-label="{label}"
             style="position:relative;width:min(100%,200px);aspect-ratio:9/16;container-type:inline-size;
                    background:linear-gradient(150deg,#526b78,#24333e 56%,#0c151e);
                    border-radius:0.65rem">
            {sample}
        </div>
    """)
    if speaker:
        st.caption(speaker)


def job_status(job):
    message = job["message"]
    if job["state"] != "running":
        return message
    seconds = job["eta_seconds"]
    if seconds is None:
        return f"{message} · Estimating time remaining…"
    if seconds < 60:
        remaining = f"{math.ceil(seconds / 5) * 5} sec"
    else:
        remaining = f"{math.ceil(seconds / 60)} min"
    return f"{message} · About {remaining} left"


@st.fragment(run_every=2)
def jobs_panel():
    account = current_owner()
    if account is None:
        st.rerun()
    show_completed = st.toggle("Include completed jobs", key="show_completed_jobs")
    jobs = list_jobs(account, include_completed=show_completed)
    if not jobs:
        st.info("Your processing queue is empty.")
        return
    if any(job["state"] in {"queued", "running"} for job in jobs):
        st.caption("Processing continues if you close this tab.")
    for job in jobs:
        label, thumbnail = job["label"], job["thumbnail"]
        if job["kind"] == "link" and job["project"]:
            source = project_root(account) / job["project"] / "source.json"
            if source.is_file():
                metadata = read_json(source)
                if label == "Video link":
                    label = source_name(metadata)
                thumbnail = thumbnail or link_thumbnail(metadata.get("thumbnail"), metadata.get("youtube_id"))
        with st.container(border=True):
            if thumbnail:
                preview, details = st.columns([1, 5], gap="small")
                preview.image(thumbnail, width=112)
            else:
                details = st.container()
            with details:
                st.text(label)
                state = "Pending" if job["state"] == "queued" else job["state"].title()
                step = job["step"] if job["state"] != "complete" else None
                st.caption(" · ".join(dict.fromkeys(filter(None, (state, step, job_status(job))))))
                if stage_times := job["stage_seconds"]:
                    st.caption(" · ".join(
                        f"{label} {format_time(round(stage_times[stage])) if stage_times[stage] >= 1 else '<1 sec'}"
                        for stage, label in STAGE_LABELS.items() if stage in stage_times
                    ))
                if job["project"] and (project_root(account) / job["project"] / "source.json").is_file() and st.button("Review clips", key=f"job-source-{job['id']}"):
                    open_source(job["project"])
                    st.rerun()
                if job["state"] == "failed" and st.button("Retry job", key=f"retry-{job['id']}"):
                    try:
                        retry_job(account, job["id"])
                    except ValueError as error:
                        st.error(str(error))
                    else:
                        st.rerun()


def queue_render(project, metadata, kind="render", export=None):
    payload = {"export": asdict(export)} if export is not None else {}
    try:
        enqueue(owner, kind, source_name(metadata), payload, project=project.name)
    except ValueError as error:
        st.error(str(error))
    else:
        set_page("Queue")
        st.rerun()


def video_search_panel():
    with st.form("video-search"):
        provider = st.selectbox("Search in", ("YouTube", "Public feed recordings"))
        query = st.text_input("Video title or topic", placeholder="For example, NASA Landsat", max_chars=200)
        search = st.form_submit_button("Search videos", type="primary")

    if search:
        st.session_state.pop("video_search_results", None)
        if not query.strip():
            st.info("Enter a video title or topic.")
        else:
            with st.spinner("Finding videos"):
                try:
                    if provider == "YouTube":
                        videos = search_youtube(query)
                    else:
                        stories, unavailable = feed_snapshot(True, current_followed() or ())
                        terms = query.casefold().split()
                        videos = [
                            {"url": story.recording, "title": story.title, "channel": story.source}
                            for story in stories if story.recording and
                            all(term in f"{story.title} {story.source}".casefold() for term in terms)
                        ][:10]
                        if unavailable:
                            st.caption("Feeds currently unavailable: " + ", ".join(unavailable))
                except RuntimeError as error:
                    st.error(str(error))
                else:
                    st.session_state["video_search_results"] = videos

    videos = st.session_state.get("video_search_results")
    if videos == []:
        st.info("No videos matched that search.")
    for index, video in enumerate(videos or ()):
        with st.container(border=True):
            st.text(video["title"])
            details = [video["channel"]] if video.get("channel") else []
            if video.get("duration"):
                details.append(format_time(video["duration"]))
            if details:
                st.caption(" · ".join(details))
            if counts := engagement_text(video, include_dislikes=True):
                st.caption(counts)
            with st.container(horizontal=True):
                st.link_button("Watch", video["url"], type="tertiary")
                st.button("Use this video", key=f"search-video-{index}", on_click=open_story_source,
                          args=(video["url"], "Link"))


def source_panel(defaults):
    st.title("Add video")
    if local_mode():
        st.link_button("Edit a clip manually", "/clip-editor/", type="tertiary")
    methods = ["Link", "Upload MP4", "Local path"]
    if SAMPLE_VIDEO.is_file():
        methods.append("Sample")
    method = st.radio("Input", methods, horizontal=True, key="source_method") if local_mode() else "Upload MP4"
    upload, local_path, url = None, "", ""
    if method == "Upload MP4":
        with st.container(key="mp4-upload"):
            upload = st.file_uploader("MP4 file", type=["mp4"])
            st.html('<p class="upload-message" role="status">Uploading MP4…</p>')
    elif method == "Local path":
        local_path = st.text_input("MP4 file path", placeholder="C:\\Videos\\episode.mp4")
    elif method == "Sample":
        st.caption("Two-speaker sample video")
        local_path = str(SAMPLE_VIDEO)
    if method != "Sample":
        url = st.text_input(
            "Link" if method == "Link" else "Original recording link (optional)",
            placeholder="Paste a video link", key="add_source_url",
        )
    with st.expander("Clip length, framing and captions"):
        settings = source_settings(defaults)
    with st.container(horizontal=True):
        submitted = st.button("Generate clips", type="primary")
        save = st.button("Save settings as defaults")
    if not (submitted or save):
        return
    if settings["clips"]["minimum"] >= settings["clips"]["maximum"]:
        st.error("Choose a range with different minimum and maximum lengths.")
    elif save:
        update_defaults(settings)
        st.success("Settings saved for future videos.")
    else:
        submit_source(settings,
                      "Local path" if method == "Sample" else method,
                      url, upload, local_path)


def update_defaults(changes):
    with processing_lock():
        latest = read_json(DEFAULTS_PATH) if DEFAULTS_PATH.exists() else {}
        write_json(DEFAULTS_PATH, {**latest, **changes})


def show_clip_context(clip):
    if clip.get("required_context"):
        st.caption("Context to keep")
        for phrase in clip["required_context"]:
            st.text(phrase)
    for field, label in (("hook", "Hook"), ("pacing", "Pacing"), ("caption_or_framing", "Caption or framing")):
        if value := clip.get("presentation", {}).get(field):
            st.caption(label)
            st.text(value)
    for index, url in enumerate(clip.get("evidence_urls", []), 1):
        st.link_button(f"Evidence {index}", url, type="tertiary")


def submit_source(defaults, method, url, upload=None, local_path=""):
    if method == "Upload MP4" and upload is None:
        st.error("Choose an MP4 to upload.")
        return
    if method == "Local path" and not local_path.strip():
        st.error("Enter the path to an MP4.")
        return

    if method == "Link" and not url.strip():
        st.error("Enter a video link.")
        return

    try:
        with st.spinner("Saving source for background processing"):
            if method == "Upload MP4":
                enqueue(owner, "upload", upload.name, {
                    "name": upload.name, "url": url, "defaults": defaults,
                }, upload=upload)
            elif method == "Local path":
                path = Path(local_path.strip().strip('"'))
                enqueue(owner, "local", path.name, {"path": str(path), "url": url, "defaults": defaults})
            else:
                enqueue(owner, "link", "Video link", {"url": url, "defaults": defaults})
    except ValueError as error:
        st.error(str(error))
        return
    except Exception:
        logging.exception("Could not queue source")
        st.error("Could not save the source for processing.")
        return
    st.session_state.source_settings_version = st.session_state.get("source_settings_version", 0) + 1
    set_page("Queue")
    st.rerun()


def rename_source(project, metadata):
    with st.expander("Edit source name"):
        with st.form(f"rename-{project.name}", border=False):
            name = st.text_input(
                "Display name", source_name(metadata), max_chars=250,
            ).strip()
            if st.form_submit_button("Save name"):
                if not name:
                    st.error("Enter a display name.")
                else:
                    path = project / "source.json"
                    with processing_lock():
                        latest = read_json(path)
                        latest["display_name"] = name
                        write_json(path, latest)
                    st.rerun()


def reset_export_dialog():
    preview = st.session_state.pop("export_preview", None)
    if preview:
        preview[1].cleanup()
    st.session_state.pop("export_saved_files", None)


@st.dialog("Export MP4", width="medium", on_dismiss=reset_export_dialog)
def export_dialog(project, metadata, clip):
    settings = project_settings(project)[1]
    st.text(source_name(metadata))
    layout, captions = st.columns(2)
    aspect = layout.selectbox("Aspect ratio", ASPECT_RATIOS)
    caption_mode = captions.selectbox("Captions", CAPTION_MODES, index=0 if settings.captions else 2)
    framing_options = ("Auto speaker tracking", "Center crop", "Fit full source")
    framing = st.selectbox("Framing", framing_options, index=framing_options.index(settings.framing))
    margin = settings.bottom_margin
    if caption_mode == "Burned in":
        position = st.slider("Caption distance from bottom (%)", 5, 45, round(margin / 12.8))
        if position != round(margin / 12.8):
            margin = round(position * 12.8)

    stored = read_json(DEFAULTS_PATH) if DEFAULTS_PATH.exists() else {}
    folder = Path(stored.get("export_folder") or Path.home() / "Downloads")
    if st.button("Choose folder", icon=":material/folder_open:"):
        try:
            selected = choose_folder(folder if folder.is_dir() else Path.home())
            if selected:
                update_defaults({"export_folder": str(selected)})
                folder = selected
        except (OSError, subprocess.SubprocessError):
            logging.exception("Could not choose export folder")
            st.error("Could not open the folder picker.")
    st.caption("Export folder")
    st.text(str(folder))

    options = (project, clip["id"], clip["start"], clip["end"], aspect, caption_mode, framing, margin, settings)
    preview = st.session_state.get("export_preview")
    if preview and preview[0] != options:
        st.session_state.pop("export_preview")
        preview[1].cleanup()
        preview = None

    preview_column, export_column = st.columns(2)
    show_preview = preview_column.button("Generate preview", disabled=preview is not None, width="stretch")
    save = export_column.button("Save MP4", type="primary", disabled=not folder.is_dir(), width="stretch")
    if (show_preview or save) and preview is None:
        temp = tempfile.TemporaryDirectory(prefix="ezprop-export-")
        try:
            with st.spinner("Rendering preview…" if show_preview else "Rendering MP4…"):
                prepare_export(project, clip, Path(temp.name), aspect, caption_mode, framing, margin)
        except ValueError as error:
            temp.cleanup()
            st.error(str(error))
        except (RuntimeError, OSError):
            temp.cleanup()
            logging.exception("Could not render export")
            st.error("Could not render this clip.")
        else:
            preview = (options, temp)
            st.session_state["export_preview"] = preview

    if preview:
        work = Path(preview[1].name)
        if save:
            try:
                stem = export_stem(source_name(metadata), clip["id"], clip["start"], aspect)
                st.session_state["export_saved_files"] = save_export(project, clip["id"], work, folder, stem)
            except ValueError as error:
                st.error(str(error))
            except OSError:
                logging.exception("Could not save export")
                st.error("Could not write to the export folder. Choose another folder and try again.")
    if paths := st.session_state.get("export_saved_files"):
        st.success("Saved " + " and ".join(path.name for path in paths))
        if st.button("Open folder", icon=":material/folder_open:"):
            try:
                os.startfile(paths[0].parent)
            except OSError:
                st.error("Could not open the export folder.")
    if preview:
        subtitles = work / "clip.srt"
        if subtitles.is_file():
            st.caption("Use CC in the preview to show the SRT captions.")
        width = {"Vertical (9:16)": 215, "Landscape (16:9)": 560, "Square (1:1)": 360}[aspect]
        st.video(
            str(work / "clip.mp4"), subtitles={"Captions": subtitles} if subtitles.is_file() else None,
            width=width, alt="Export preview",
        )


def review_card(project, metadata, clip, title, saved, decision, *, allow_export=False):
    clip_id = clip["id"]
    key = f"{project.name}-{clip_id}"
    start, end = clip["start"] / FPS, clip["end"] / FPS
    video = clip_file(project, clip_id)
    with st.container(border=True):
        st.markdown(f"#### {title}")
        st.text(source_name(metadata))
        st.caption(f"{format_time(start, True)}–{format_time(end, True)} · {end - start:.1f} s")
        if video.is_file():
            with st.container(horizontal=True, horizontal_alignment="center"):
                preview_video(video, 186, f"{title} preview")
        st.write(clip["reason"])
        if discovery := clip.get("discovery"):
            with st.expander("Source and context"):
                st.link_button("Watch recording", discovery["source_url"], type="tertiary")
                show_clip_context(discovery)
        elif clip.get("required_context") or any(clip.get("presentation", {}).values()):
            with st.expander("Editing notes"):
                show_clip_context(clip)

        caption = saved.get("copy", clip["copy"])
        next_decision = None
        if decision == "Waiting":
            with st.form(f"review-{key}", border=False):
                caption = st.text_area("Post copy", caption, height=95)
                left, right = st.columns(2)
                approved = left.form_submit_button("Approve", type="primary", width="stretch")
                rejected = right.form_submit_button("Reject", width="stretch")
            if approved or rejected:
                next_decision = "Approved" if approved else "Rejected"
        else:
            if caption:
                st.text(caption)
            if decision == "Approved":
                if allow_export and video.is_file():
                    if local_mode() and os.name == "nt":
                        if st.button("Export MP4", key=f"export-{key}", type="primary", width="stretch"):
                            reset_export_dialog()
                            export_dialog(project, metadata, clip)
                    else:
                        st.link_button("Export MP4", f"/private-media/{project.name}/{video.name}?download=1",
                                       type="primary", width="stretch")
                label, target = "Undo approval", "Waiting"
            elif decision == "Rejected":
                label, target = "Move to Trash", "Trash"
            else:
                label, target = "Restore to Rejected", "Rejected"
            if st.button(label, key=f"decision-{key}", width="stretch"):
                next_decision = target
        if next_decision:
            if next_decision == "Approved" and not caption.strip():
                st.error("Add post copy before approving.")
                return
            changed = save_review(project, clip_id, next_decision, caption, expected=decision)
            if changed and decision == "Waiting" and next_decision == "Rejected":
                with processing_lock():
                    if DEFAULTS_PATH.exists() and read_json(DEFAULTS_PATH).get("auto_clean_rejected", False):
                        clean_rejected(projects)
            st.rerun()


def clips_panel(projects, page, defaults):
    st.title({"Waiting": "Clips to review", "Approved": "Approved clips", "Rejected": "Rejected clips"}[page])
    view = page
    if page == "Rejected":
        def change_cleanup():
            cleanup = st.session_state["auto_clean_rejected"]
            update_defaults({"auto_clean_rejected": cleanup})
            if cleanup:
                clean_rejected(projects)

        st.toggle(
            "Automatically move older rejected clips to Trash",
            value=defaults.get("auto_clean_rejected", False),
            help="When more than 50 clips are rejected, move the 10 oldest to recoverable Trash.",
            key="auto_clean_rejected", on_change=change_cleanup,
        )
        view = st.radio("Show", ("Rejected", "Trash"), horizontal=True, label_visibility="collapsed")

    rows = []
    for project, metadata in projects.items():
        picks = saved_picks(project)
        if not picks:
            continue
        review = read_review(project)["clips"]
        for clip, label in labeled_clips(picks):
            saved = review.get(str(clip["id"]), {})
            if review_decision(saved) != view:
                continue
            if view == "Waiting" and not clip_file(project, clip["id"]).is_file():
                continue
            rows.append((project, metadata, clip, label, saved))

    if not rows:
        st.info({
            "Approved": "Approved clips will appear here for export.",
            "Waiting": "New clips will appear here when they are ready to review.",
            "Rejected": "Rejected clips will appear here.",
            "Trash": "Trash is empty.",
        }[view])
        return
    page_size = 12
    if len(rows) > page_size:
        last = (len(rows) - 1) // page_size + 1
        batch = st.selectbox("Page", range(1, last + 1), key=f"clip-page-{view}") - 1
        rows = rows[batch * page_size:(batch + 1) * page_size]
    st.html(PLAYBACK_CONTROLS, unsafe_allow_javascript=True)
    with st.container(key="clip-grid"):
        for offset in range(0, len(rows), 3):
            group = rows[offset:offset + 3]
            for column, row in zip(st.columns(3, gap="medium"), group):
                with column:
                    review_card(*row, view, allow_export=view == "Approved")


def queue_panel(project, picks):
    rows = queue(project, picks)
    buffer = Buffer.configured() if local_mode() else None
    draft_mode = bool(buffer) and st.toggle("Enable Buffer test drafts", value=False)
    st.caption("Buffer drafts only" if draft_mode else "Dry run · local queue preview")
    if not rows:
        st.info("Approve a clip and select at least one destination to add it to the queue.")
        return
    table = []
    for row in rows:
        draft = row["draft"]
        status = draft["status"] if draft_mode else "Dry run · queued"
        table.append({
            "Clip": f"{row['label']} · {row['file'].name}",
            "Destination": DESTINATIONS[row["destination"]],
            "Post copy": draft.get("copy", row["copy"]) if draft_mode else row["copy"],
            "Status": f"{status} · {draft['id']}" if draft_mode and draft.get("id") else status,
        })
    st.table(table)
    if not draft_mode:
        return
    for row in rows:
        draft = row["draft"]
        if draft.get("message") or draft["status"] == "Submitting":
            message = draft.get("message", "Check the test channel for an interrupted attempt.")
            st.caption(f"{row['label']} · {DESTINATIONS[row['destination']]} · {message}")
    can_submit = any(row["draft"]["status"] in RETRYABLE for row in rows)
    if st.button("Create or retry Buffer drafts", type="primary", disabled=not can_submit):
        with st.status("Checking connected test channels") as status:
            try:
                submit_drafts(project, picks, buffer, lambda message: status.update(label=message))
            except Exception as error:
                status.update(label="Buffer request failed", state="error")
                st.error(str(error))
            else:
                st.rerun()


def review_exports(project, job):
    picks = saved_picks(project)
    _, export = project_settings(project)
    if job and (queued_export := json.loads(job["payload"]).get("export")) is not None:
        export = ExportSettings.from_saved(queued_export)
    ready = frozenset(clip["id"] for clip in picks or [] if render_is_current(project, clip["id"], export))
    return picks, export, ready


@st.fragment(run_every=2)
def active_source_status(owner, project, job_id, ready):
    if current_owner() != owner:
        st.rerun()
    job = active_job(owner, project.name)
    if job is None or job["id"] != job_id or review_exports(project, job)[2] != ready:
        st.rerun()
    st.info(job_status(job))


if os.getenv("EZPROP_SERVER") != "1":
    st.title(APP_NAME)
    st.error("Start EzProp with python server.py to use accounts and background jobs.")
    st.stop()
owner = current_owner()
if owner is None:
    st.title("Sign in to EzProp")
    st.link_button("Sign in to EzProp", "/account/login", type="primary")
    st.stop()
DATA = project_root(owner)
DATA.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
DEFAULTS_PATH = DATA.parent / "settings.json"
defaults = read_json(DEFAULTS_PATH) if DEFAULTS_PATH.exists() else {}
projects = {
    path.parent: read_json(path)
    for path in sorted(
        DATA.glob("*/source.json"),
        key=lambda path: path.with_name("source.mp4").stat().st_mtime
        if path.with_name("source.mp4").exists() else 0,
        reverse=True,
    )
}

project = DATA / st.session_state.get("source_selection", "")
page = st.session_state.get("page", "Home")
if page == "Review" and project not in projects:
    page = "Saved"
with st.sidebar, st.container(key="studio-navigation"):
    st.html(f'<div class="sidebar-brand">{APP_NAME}</div>')
    for label, icon, target in (
        ("Home", ":material/home:", "Home"),
        ("Discover", ":material/search:", "Find Content"),
        ("Add video", ":material/add:", "Add Source"),
    ):
        st.button(label, key=f"nav-{target}", icon=icon, width="stretch",
                  type="primary" if page == target else "tertiary", disabled=page == target,
                  on_click=set_page, args=(target,))

    for group, links in (
        ("Videos", (
            ("Saved videos", ":material/folder_open:", "Saved"),
            ("Processing queue", ":material/pending_actions:", "Queue"),
        )),
        ("Clips", (
            ("Needs review", ":material/movie:", "Waiting"),
            ("Approved", ":material/check_circle:", "Approved"),
            ("Rejected", ":material/block:", "Rejected"),
        )),
    ):
        slug = group.lower()
        with st.container(key=f"ez-nav-group-{slug}"):
            st.html(f'<button type="button" class="ez-nav-trigger" aria-expanded="false">{group}</button>')
            with st.container(key=f"ez-nav-items-{slug}"):
                for label, icon, target in links:
                    selected = page == target or (page == "Review" and target == "Saved")
                    st.button(label, key=f"nav-{target}", icon=icon, width="stretch",
                              type="primary" if selected else "tertiary",
                              disabled=selected and page != "Review", on_click=set_page, args=(target,))

    if not local_mode() and st.button("Sign out", type="tertiary", icon=":material/logout:"):
        sign_out(st.context.cookies.get(COOKIE))
        st.session_state.clear()
        st.rerun()
    st.html(Path(__file__).with_name("sidebar_controls.html"), unsafe_allow_javascript=True)


if page == "Home":
    home_panel(projects)
elif page == "Find Content":
    find_content_panel()
elif page == "Add Source":
    source_panel(defaults)
elif page == "Saved":
    source_library(projects)
elif page == "Queue":
    st.title("Processing queue")
    jobs_panel()
elif page in {"Approved", "Waiting", "Rejected"}:
    clips_panel(projects, page, defaults)
if page != "Review":
    st.stop()

metadata = projects[project]
st.html(f'<h1 class="source-title">{escape(source_name(metadata))}</h1>')
source_details = st.container(horizontal=True, vertical_alignment="center")
source_details.caption(f"{format_time(metadata['duration'])} source")
if ideology := metadata.get("ideology"):
    source_details.caption(ideology)
if metadata.get("youtube_id"):
    source_details.link_button("Watch on YouTube", youtube_url(metadata["youtube_id"]),
                               type="tertiary", icon=":material/open_in_new:")
elif metadata.get("link_host") and metadata.get("url"):
    source_details.link_button("Open original link", metadata["url"], type="tertiary", icon=":material/open_in_new:")
elif metadata.get("url"):
    source_details.text(metadata["url"])
rename_source(project, metadata)

job = active_job(owner, project.name)
picks, export, ready = review_exports(project, job)
incomplete = picks is None or len(ready) < len(picks)
if job:
    active_source_status(owner, project, job["id"], ready)
    st.button("Open processing queue", on_click=set_page, args=("Queue",))
elif incomplete:
    st.info("This video is only partly processed.")
    action = "Resume processing" if picks is None else "Render remaining clips" if ready else "Render clips"
    if st.button(action, type="primary"):
        queue_render(project, metadata)
else:
    default_export = ExportSettings.from_saved(defaults.get("export", {}))
    if picks and default_export != export and st.button("Re-render with saved export defaults"):
        queue_render(project, metadata, export=default_export)
    if not any(clip.get("speaker_exchange") for clip in picks) and st.button("Find a speaker exchange"):
        queue_render(project, metadata, kind="exchange")
    if not picks:
        st.info("No self-contained clips met the selection criteria.")
        if st.button("Retry clip selection", type="primary"):
            queue_render(project, metadata, kind="retry_selection")
        st.stop()

if not ready:
    st.stop()
review = read_review(project)
st.subheader("Clip review")
if incomplete:
    st.caption(f"{len(ready)} of {len(picks)} clips ready")
st.html(PLAYBACK_CONTROLS, unsafe_allow_javascript=True)
cards = []
for clip, label in labeled_clips(picks):
    saved = review["clips"].get(str(clip["id"]), {})
    decision = review_decision(saved)
    if clip["id"] in ready and decision != "Trash":
        cards.append((clip, label, saved, decision))
with st.container(key="clip-grid"):
    for offset in range(0, len(cards), 3):
        group = cards[offset:offset + 3]
        for column, card in zip(st.columns(3, gap="medium"), group):
            with column:
                review_card(project, metadata, *card)

if job or incomplete:
    st.stop()
destination_key = f"destinations-{project.name}"


def destinations_changed():
    if current_owner() == owner:
        save_destinations(project, st.session_state[destination_key])


with st.expander("Publishing queue"):
    st.multiselect(
        "Destinations", list(DESTINATIONS), default=review["destinations"],
        format_func=DESTINATIONS.get, key=destination_key, on_change=destinations_changed,
        placeholder="Choose channels for approved clips",
    )
    queue_panel(project, picks)
