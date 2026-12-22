/**
 * 文件说明：用户自定义运动接口（controller 层）。
 * 职责：我的运动的新增、查询、改名、停用/启用与删除。
 * 被谁调用：前端经网关 /api/sport/my-types/** 访问（StripPrefix=1 后到达本类）。
 * 依赖：UserSportService。
 * 鉴权说明：本类接口均需登录。
 */
package com.yuedong.sport.controller;

import com.yuedong.common.domain.R;
import com.yuedong.sport.domain.dto.UserSportFormDTO;
import com.yuedong.sport.domain.vo.UserSportVO;
import com.yuedong.sport.service.UserSportService;
import jakarta.validation.Valid;
import lombok.RequiredArgsConstructor;
import org.springframework.web.bind.annotation.DeleteMapping;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.PathVariable;
import org.springframework.web.bind.annotation.PostMapping;
import org.springframework.web.bind.annotation.PutMapping;
import org.springframework.web.bind.annotation.RequestBody;
import org.springframework.web.bind.annotation.RequestMapping;
import org.springframework.web.bind.annotation.RequestParam;
import org.springframework.web.bind.annotation.RestController;

import java.util.List;

/** 数据按当前登录用户隔离。 */
@RestController
@RequestMapping("/sport/my-types")
@RequiredArgsConstructor
public class UserSportController {

    private final UserSportService userSportService;

    /** all=true 时包含已停用项，供管理弹窗使用。 */
    @GetMapping
    public R<List<UserSportVO>> list(@RequestParam(value = "all", defaultValue = "false") boolean all) {
        return R.ok(userSportService.listMy(all));
    }

    @PostMapping
    public R<Long> create(@Valid @RequestBody UserSportFormDTO dto) {
        return R.ok(userSportService.create(dto));
    }

    /** 修改名称与图标；已有记录时名称不可修改。 */
    @PutMapping("/{id}")
    public R<Void> update(@PathVariable("id") Long id, @Valid @RequestBody UserSportFormDTO dto) {
        userSportService.update(id, dto);
        return R.ok();
    }

    /** 无记录物理删除，有记录转为停用，返回处理结果提示。 */
    @DeleteMapping("/{id}")
    public R<String> delete(@PathVariable("id") Long id) {
        return R.ok(userSportService.delete(id));
    }

    @PutMapping("/{id}/enable")
    public R<Void> enable(@PathVariable("id") Long id) {
        userSportService.enable(id);
        return R.ok();
    }
}
